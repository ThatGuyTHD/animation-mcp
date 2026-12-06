"""Scene context in the solve and the checks (M2), on small synthetic fixtures."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import kinematics as K
from animation_mcp import scene as SC
from animation_mcp import scene_context as CX
from animation_mcp import server as api
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.game_context import CF
from animation_mcp.geometry import world_transforms
from animation_mcp.schemas import Program
from test_game_context import call, synthetic_context_dict

STAND = [{"time": 0, "body": {"pelvis": {"turn": 0}}}, {"time": 1.0, "body": {"pelvis": {"turn": 0}}}]
WIDE = [{"time": t, "body": {"right_foot": {"at": [1.3, 0, 0]}, "left_foot": {"at": [-1.3, 0, 0]}}} for t in (0, 1.0)]
LUNE = shutil.which("lune") or (str(Path.home() / ".aftman" / "bin" / "lune.exe")
                                if (Path.home() / ".aftman" / "bin" / "lune.exe").is_file() else None)


def turning(s):
    """A root that turns in place: 180 degrees per second, standing height."""
    return CF.from_quat((0.0, 3.0, 0.0), K.q_axis_angle((0, 1, 0), math.pi * s))


def whirling(s):
    """A root swung round a pole two studs away, facing along its path (a whirl)."""
    a = 2 * math.pi * s
    return CF.from_quat((2 * math.cos(a), 3.0, 2 * math.sin(a)), K.q_axis_angle((0, 1, 0), -a))


class ContextBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": self.temp.name + "/state",
                                           "ANIMMCP_EXPORT_DIR": self.temp.name + "/exports"})
        self.env.start()
        api.registry.shutdown()
        api.registry.live.clear()

    def tearDown(self):
        api.registry.shutdown()
        api.registry.live.clear()
        self.env.stop()
        self.temp.cleanup()

    def session(self, name, poses):
        s = call("create_rig_session", rig="r6_classic", engine="fallback")
        call("author_poses", session_id=s["session_id"], name=name, poses=poses)
        call("solve_animation", session_id=s["session_id"])
        return s["session_id"]

    def scene_with(self, caster_poses=None, victim_poses=None, caster_root=None, victim_root=None, pins=None,
                   name="ctx"):
        caster = self.session("C_Move", caster_poses or [
            {"time": 0, "body": {"right_hand": {"at": [1.2, 4.2, -1.4]}}},
            {"time": 0.5, "body": {"pelvis": {"turn": 25, "lean": 10}, "right_hand": {"at": [0.6, 5.2, -1.2]}}},
            {"time": 1.0, "body": {"pelvis": {"turn": -15}, "right_hand": {"at": [1.5, 3.6, -1.6]}}}])
        victim = self.session("V_Hang", victim_poses or [
            {"time": 0, "joints": {"Left Arm": [0, 0, -40]}},
            {"time": 1.0, "joints": {"Left Arm": [0, 0, -80], "Head": [20, 0, 0]}}])
        data = synthetic_context_dict({})
        n = len(data["story"]["s"])
        for actor, fn in (("caster", caster_root), ("victim", victim_root)):
            if fn is not None:
                data["story"][actor]["root"] = [fn(i / 60).components() for i in range(n)]
        data["notes"]["clip_sources"] = {"C_Move": {"session_id": caster, "revision": None},
                                         "V_Hang": {"session_id": victim, "revision": None}}
        path = Path(self.temp.name) / f"{name}.json"
        path.write_text(json.dumps(data))
        scene = call("load_game_context", path=str(path), actors={"caster": ["C_Move"], "victim": ["V_Hang"]},
                     pins=pins or [], name=name)
        return scene, caster, victim

    def program(self, sid):
        call("solve_animation", session_id=sid)
        session = api.registry.resolve(sid)
        return session.program, session.bake, session.lib.rig(session.plan.rig)


GRIP = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
        "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]}, "spans": [[0.3, 0.6]]}


class ContextInThePlan(ContextBase):
    def test_context_is_part_of_the_plan_and_source_hash_and_derives_tags(self):
        scene, caster, _ = self.scene_with()
        before = call("get_session_status", session_id=caster)["source_hash"]
        out = call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        self.assertEqual(out["context"]["actor"], "caster")
        plan = call("get_plan", session_id=caster)["plan"]
        ctx = plan["context"]
        self.assertEqual((ctx["scene_id"], ctx["scene_revision"]), (scene["scene_id"], scene["scene_revision"]))
        self.assertRegex(ctx["root"]["blob"], r"^[a-f0-9]{64}$")
        self.assertNotEqual(call("get_session_status", session_id=caster)["source_hash"], before)
        prog, _, _ = self.program(caster)
        # hrp_track walks 1.5 studs/s and rises 0.4 s^2: game-driven all along, airborne past s = sqrt(0.5)
        self.assertEqual(prog.tags["game_driven_root"], [[0, prog.frames - 1]])
        first_air = next(f for f in range(prog.frames) if 3 + 0.4 * (f / 60) ** 2 > 3.2)
        self.assertEqual(prog.tags["airborne"], [[first_air, prog.frames - 1]])
        # slow motion: the grab freeze at s 0.2 (one story instant) and the catch freeze, hold and ramp tail
        holds = prog.tags["slow_motion_hold"]
        self.assertEqual(holds[0], [12, 12])
        self.assertEqual(holds[1][0], 36)
        self.assertNotIn("held_by_partner", prog.tags)

    def test_clearing_a_context_that_is_not_there_keeps_the_revision(self):
        _, caster, _ = self.scene_with()
        before = call("get_session_status", session_id=caster)["revision"]
        out = call("set_scene_context", session_id=caster, clear=True)
        self.assertIsNone(out["context"])
        self.assertEqual(call("get_session_status", session_id=caster)["revision"], before)

    def test_pins_tag_the_held_body_and_rederive_its_root_from_its_own_pose(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        prog, bake, rig = self.program(victim)
        self.assertEqual(prog.tags["held_by_partner"], [[18, 35]])  # s 0.3 <= s < 0.6, both edges
        roots = CX.bake_world_roots(prog, rig, bake)
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        for f in (18, 26, 35):
            pose = {j: bake.local_quats[j][f] for j in bake.joints}
            pos, rot = world_transforms(rig, pose, bake.root_pos[f])
            head = roots[f].point(K.vsub(K.vadd(pos["Head"], K.qrot(rot["Head"], (0, 0.5, 0))), (0, 3, 0)))
            hand = poser.pose(f / 60)["caster"].point("Right Arm", (0.5, -1.97, 0))
            self.assertLess(K.vdist(head, hand), 1e-5)
        for f in (17, 36):  # outside the pin the captured root stands
            self.assertLess(K.vdist(roots[f].p, poser.actors["victim"].root.at(f / 60).p), 1e-5)
        # editing the held body moves its head; the solve re-pins it from the new pose
        status = call("get_session_status", session_id=victim)
        call("edit_pose", session_id=victim, expected_revision=status["revision"], beat_id="pose_1",
             joints={"Head": [45, 0, 0], "Left Arm": [0, 0, -80]})
        prog, bake, rig = self.program(victim)
        roots = CX.bake_world_roots(prog, rig, bake)
        pose = {j: bake.local_quats[j][30] for j in bake.joints}
        pos, rot = world_transforms(rig, pose, bake.root_pos[30])
        head = roots[30].point(K.vsub(K.vadd(pos["Head"], K.qrot(rot["Head"], (0, 0.5, 0))), (0, 3, 0)))
        self.assertLess(K.vdist(head, poser.pose(0.5)["caster"].point("Right Arm", (0.5, -1.97, 0))), 1e-5)

    def test_staleness_comes_from_the_scene_or_a_partner_never_from_itself(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        status = call("get_session_status", session_id=victim)
        self.assertFalse(status["scene_context"]["stale"])
        # its own edits never make it stale
        call("edit_pose", session_id=victim, expected_revision=status["revision"], beat_id="pose_1",
             joints={"Head": [30, 0, 0]})
        self.assertFalse(call("get_session_status", session_id=victim)["scene_context"]["stale"])
        # the partner (pinned to 'latest') moves on: stale, naming the clip
        c = call("get_session_status", session_id=caster)
        call("edit_pose", session_id=caster, expected_revision=c["revision"], beat_id="pose_1",
             body={"pelvis": {"turn": 40}})
        stale = call("get_session_status", session_id=victim)["scene_context"]
        self.assertTrue(stale["stale"])
        self.assertEqual([row["what"] for row in stale["changed"]], ["C_Move"])
        # the scene moves on: stale again after a refresh, until refreshed again
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        self.assertFalse(call("get_session_status", session_id=victim)["scene_context"]["stale"])
        call("update_scene", scene_id=scene["scene_id"], floor_y=0.25)
        stale = call("get_session_status", session_id=victim)["scene_context"]
        self.assertEqual(stale["changed"][0]["what"], "scene")
        # clearing removes the context (and its world plants)
        out = call("set_scene_context", session_id=victim, clear=True)
        self.assertIsNone(out["context"])
        self.assertNotIn("scene_context", call("get_session_status", session_id=victim))

    def test_a_partner_reopened_under_new_code_does_not_stale_its_dependents(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        before = call("get_session_status", session_id=caster)["revision"]
        api.registry.live.pop(caster, None)  # as if the server restarted with other code
        path = Path(os.environ["ANIMMCP_STATE_DIR"]) / f"{caster}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["implementation_hash"] = "older code"
        path.write_text(json.dumps(data), encoding="utf-8")
        call("solve_animation", session_id=caster)  # reopened and saved: a new revision of the same plan
        self.assertGreater(call("get_session_status", session_id=caster)["revision"], before)
        status = call("get_session_status", session_id=victim)["scene_context"]
        self.assertFalse(status["stale"], status)
        self.assertTrue(status["reopened"][0].startswith("C_Move r"), status)

    def test_a_session_that_is_not_a_scene_clip_is_refused(self):
        scene, _, _ = self.scene_with()
        other = self.session("Other", STAND)
        with self.assertRaisesRegex(ValueError, "not a clip of that scene"):
            call("set_scene_context", session_id=other, scene_id=scene["scene_id"])


class SpanTagEdges(ContextBase):
    """A tag changes a check only inside its own frames: both edges of every span are tested."""

    def snap_session(self):
        sid = self.session("Snap", [
            {"time": 0, "joints": {"Right Arm": [0, 0, 0]}},
            {"time": 0.5, "joints": {"Right Arm": [0, 0, 0]}},
            {"time": 0.5167, "joints": {"Right Arm": [-150, 0, 0]}, "ease": "linear"},
            {"time": 1.0, "joints": {"Right Arm": [-150, 0, 0]}}])
        return sid

    def pops(self, sid):
        report = call("critique_motion", session_id=sid, verbose=True)  # every finding, changed or not
        return [f for f in report["findings"] if f["gate"] == "joint_motion" and "Right Arm" in f["message"]]

    def test_deliberate_snap_silences_the_pop_only_inside_its_span(self):
        sid = self.snap_session()
        pops = self.pops(sid)
        self.assertTrue(pops, "the snap should read as a pop without a tag")
        pop = pops[0]["frames"][0]
        for span, silenced in (([pop, pop], True), ([pop - 3, pop - 1], False), ([pop + 1, pop + 4], False)):
            with self.subTest(span=span):
                call("set_span_tags", session_id=sid,
                     tags=[{"tag": "deliberate_snap", "start": span[0] / 60, "end": span[1] / 60}])
                found = [f for f in self.pops(sid) if pop in f["frames"]]
                self.assertEqual(not found, silenced, found)

    def sinking_session(self):
        # the body crouches through the floor between 0.4 and 0.6 s
        return self.session("Sink", [
            {"time": 0, "body": {"pelvis": {"turn": 0}}},
            {"time": 0.4, "root_offset": [0, 0, 0]},
            {"time": 0.5, "root_offset": [0, -1.2, 0]},
            {"time": 0.6, "root_offset": [0, 0, 0]},
            {"time": 1.0, "root_offset": [0, 0, 0]}])

    def test_airborne_skips_ground_clearance_only_inside_its_span(self):
        sid = self.sinking_session()
        report = call("critique_motion", session_id=sid, detail=True, verbose=True)
        sinking = [f for f in report["findings"] if f["gate"] == "ground_clearance"]
        self.assertTrue(sinking)
        # find the frames that sink, then tag exactly them, then one frame short at each edge
        prog, bake, rig = self.program(sid)
        low = []
        for f in range(bake.frames):
            if bake.root_pos[f][1] < -0.08:
                low.append(f)
        a, b = low[0], low[-1]
        for span, silenced in (((a - 2, b + 2), True), ((a + 1, b + 2), False), ((a - 2, b - 1), False)):
            with self.subTest(span=span):
                call("set_span_tags", session_id=sid, tags=[{"tag": "airborne", "start": span[0] / 60, "end": span[1] / 60}])
                report = call("critique_motion", session_id=sid, detail=True, verbose=True)
                found = [f for f in report["findings"] if f["gate"] == "ground_clearance"]
                self.assertEqual(not found, silenced, (span, low, found))

    def test_game_driven_root_skips_skating_only_inside_its_span(self):
        # the feet skate across the clip floor between 0.3 and 0.7 s (a root slide with planted-looking feet)
        sid = self.session("Skate", [
            {"time": 0, "body": {"pelvis": {"turn": 0}}},
            {"time": 0.3, "root_offset": [0, 0, 0]},
            {"time": 0.7, "root_offset": [2.5, 0, 0]},
            {"time": 1.0, "root_offset": [2.5, 0, 0]}])

        def skating():
            notes = call("critique_motion", session_id=sid, verbose=True)["craft"]["notes"]
            return [n for n in notes if n["principle"] == "contact"]

        found = skating()
        self.assertTrue(found)
        a, b = found[0]["frames"]
        for span, silenced in (((a - 3, b + 3), True), ((a + 4, b + 3), False), ((a - 3, b - 4), False)):
            with self.subTest(span=span):
                call("set_span_tags", session_id=sid,
                     tags=[{"tag": "game_driven_root", "start": span[0] / 60, "end": span[1] / 60}])
                self.assertEqual(not skating(), silenced)

    def test_beat_spans_cover_their_transitions_and_validate(self):
        sid = self.snap_session()
        with self.assertRaises(ValueError):
            call("set_span_tags", session_id=sid, tags=[{"tag": "flying", "start": 0, "end": 1}])
        with self.assertRaises(ValueError):
            call("set_span_tags", session_id=sid, tags=[{"tag": "airborne", "from_beat": "nope", "to_beat": "pose_1"}])
        out = call("set_span_tags", session_id=sid, tags=[{"tag": "deliberate_snap", "from_beat": "pose_2", "to_beat": "pose_2"}])
        prog, _, _ = self.program(sid)
        meta = prog.beat_meta["pose_2"]
        self.assertEqual(prog.tags["deliberate_snap"], [[meta["start"], meta["end"]]])
        self.assertIn("deliberate_snap", out["tags"])


class WorldFeet(ContextBase):
    def feet(self, prog, bake, rig):
        """Per frame and foot, on the floor the plants stand on: the foot's planted point (the
        leg's bottom centre), its lowest corner's height, and the leg's world rotation."""
        from animation_mcp.world_feet import lowest_corner

        hrp = tuple(prog.context.get("hrp_offset") or (0.0, 3.0, 0.0)) if prog.context else (0.0, 3.0, 0.0)
        roots = CX.bake_world_roots(prog, rig, bake) or [CF.from_quat(hrp, K.IDENTITY)] * bake.frames
        floor = float((prog.context or {}).get("floor_y", 0.0))
        out = {"right": [], "left": []}
        for f in range(bake.frames):
            pos, rot = world_transforms(rig, {j: bake.local_quats[j][f] for j in bake.joints}, bake.root_pos[f])
            for side, leg in (("right", "Right Leg"), ("left", "Left Leg")):
                tip = roots[f].point(K.vsub(K.vadd(pos[leg], K.qrot(rot[leg], tuple(rig.leaf_tail(leg)))), hrp))
                low = roots[f].point(K.vsub(lowest_corner(rig, leg, pos, rot), hrp))[1] - floor
                out[side].append((tip, low, K.qmul(roots[f].quat(), rot[leg])))
        return out

    def test_turning_root_slides_feet_until_planted_then_steps_within_the_twist_limit(self):
        scene, caster, _ = self.scene_with(caster_poses=STAND, caster_root=turning)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        report = call("critique_motion", session_id=caster)
        slides = [f for f in report["findings"] if f["gate"] == "world_foot_slide"]
        self.assertEqual(len(slides), 2, report["findings"])  # both feet skate on the game's floor
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0, "end": 1.0},
                                                             {"foot": "left", "start": 0, "end": 1.0}])
        prog, bake, rig = self.program(caster)
        plants = [d for d in bake.diagnostics if d.get("kind") == "world_plant"]
        self.assertEqual(len(plants), 2)
        for row in plants:
            self.assertEqual(row["status"], "passed", row)
            self.assertLessEqual(row["max_slide"], 0.1)
            self.assertLessEqual(row["max_twist_deg"], 45.0 + 1e-6)
            self.assertLessEqual(row["max_vertical_error"], 0.1)  # against the floor, not a spot's own height
            self.assertGreaterEqual(len(row["steps"]), 2)  # 180 degrees of turn needs steps
            # feet standing under the hips turn in short steps: a rigid leg would have to swing its
            # foot out a stud to lift it, so they shuffle round instead, and say how far
            self.assertEqual(row["shuffles"], row["steps"])
            self.assertLess(row["shuffle_travel"] / len(row["steps"]), 0.75)
            self.assertNotIn("release_frames", row)  # it runs to the clip's last frame: nothing to release into
        # feet take turns: a foot leaves its spot only once the other has landed
        right, left = ({f for a, b in r["steps"] for f in range(a + 1, b)} for r in plants)
        self.assertFalse(right & left, (plants[0]["steps"], plants[1]["steps"]))
        feet = self.feet(prog, bake, rig)
        for side, track in feet.items():
            for f in range(1, len(track)):
                (a, _, qa), (b, _, qb) = track[f - 1], track[f]
                self.assertLess(K.q_angle_deg(qa, qb), 30.0, (side, f))
                self.assertLess(math.hypot(b[0] - a[0], b[2] - a[2]) * prog.fps, 12.0, (side, f))  # a shuffle, not a kick
        self.assertLess(max(abs(b[1] - a[1]) for a, b in zip(bake.root_pos, bake.root_pos[1:])), 0.051)  # no jolts
        report = call("critique_motion", session_id=caster)
        self.assertFalse([f for f in report["findings"] if f["gate"] == "world_foot_slide"], report["findings"])
        status = call("get_session_status", session_id=caster)
        self.assertIn("scene_context", status)

    def test_a_wide_stance_lifts_its_steps_round_the_outside_without_a_whip(self):
        def fast(s):  # 360 degrees per second
            return CF.from_quat((0.0, 3.0, 0.0), K.q_axis_angle((0, 1, 0), 2 * math.pi * s))

        scene, caster, _ = self.scene_with(caster_poses=WIDE, caster_root=fast)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0, "end": 1.0},
                                                             {"foot": "left", "start": 0, "end": 1.0}])
        prog, bake, rig = self.program(caster)
        plants = {d["foot"]: d for d in bake.diagnostics if d.get("kind") == "world_plant"}
        for row in plants.values():
            self.assertEqual(row["status"], "passed", row)
            self.assertGreaterEqual(len(row["steps"]), 3)
            self.assertNotIn("shuffles", row)  # long steps lift ...
            self.assertGreaterEqual(row["max_step_lift"], 0.15)
            self.assertLess(row.get("step_floor_travel", 0.0), 0.05)  # ... rather than sliding along the floor
        right, left = ({f for a, b in r["steps"] for f in range(a + 1, b)} for r in plants.values())
        self.assertFalse(right & left)  # one foot in the air at a time
        feet = self.feet(prog, bake, rig)
        for side, track in feet.items():
            other = feet["left" if side == "right" else "right"]
            for f in range(1, len(track)):
                # the step that crossed under its hip used to flip through it (104 deg, 199 studs/s)
                self.assertLess(K.q_angle_deg(track[f - 1][2], track[f][2]), 45.0, (side, f))
                self.assertLess(math.hypot(track[f][0][0] - track[f - 1][0][0],
                                           track[f][0][2] - track[f - 1][0][2]) * prog.fps, 70.0, (side, f))
            for a, b in plants[side]["steps"]:
                start = math.hypot(track[a][0][0] - other[a][0][0], track[a][0][2] - other[a][0][2])
                for f in range(a + 1, b):
                    # mid-step the foot is up, and it swings round the outer side: never nearer the
                    # other foot than where it started
                    self.assertGreater(track[f][1], 0.05, (side, f))
                    gap = math.hypot(track[f][0][0] - other[f][0][0], track[f][0][2] - other[f][0][2])
                    self.assertGreater(gap, start - 0.05, (side, f))

    def test_a_failed_plant_says_why_in_the_solve_and_in_critique(self):
        def spin(s):  # two turns a second: shuffling feet under the hips cannot keep up
            return CF.from_quat((0.0, 3.0, 0.0), K.q_axis_angle((0, 1, 0), 4 * math.pi * s))

        scene, caster, _ = self.scene_with(caster_poses=STAND, caster_root=spin)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0, "end": 1.0},
                                                             {"foot": "left", "start": 0, "end": 1.0}])
        solved = call("solve_animation", session_id=caster)
        rows = {row["foot"]: row for row in solved["world_plants"]}
        self.assertEqual(set(rows), {"right", "left"})
        failed = [row for row in rows.values() if row["status"] == "failed"]
        self.assertTrue(failed, rows)
        report = call("critique_motion", session_id=caster)
        lines = [f["message"] for f in report["findings"] if f["gate"] == "constraints"]
        for row in failed:
            line = next(m for m in lines if m.startswith(row["id"]))
            self.assertIn(row["failed_because"][0], line)  # what failed, not a contact "error 0.00001"
        metrics = {m["id"]: m for m in report["constraint_metrics"] if m.get("kind") == "world_plant"}
        self.assertEqual(metrics[failed[0]["id"]]["failed_because"], failed[0]["failed_because"])

    def test_a_plant_eases_a_hovering_foot_onto_the_floor_and_releases_back_to_the_clip(self):
        raised = [{"time": 0, "body": {"pelvis": {"offset": [0, 0.08, 0]}}},
                  {"time": 1.0, "body": {"pelvis": {"offset": [0, 0.08, 0]}}}]
        scene, caster, _ = self.scene_with(caster_poses=raised, caster_root=turning)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        _, authored, _ = self.program(caster)
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0.2, "end": 0.5}])
        prog, bake, rig = self.program(caster)
        row = next(d for d in bake.diagnostics if d.get("kind") == "world_plant")
        self.assertEqual(row["status"], "passed", row)
        ease = row["eases_onto_floor"]
        self.assertGreater(ease["from_height"], 0.05)  # the clip stands the foot off the floor ...
        right = self.feet(prog, bake, rig)["right"]
        for f in range(ease["frames"][1], row["end"] + 1):
            if not any(a <= f <= b for a, b in row["steps"]):
                self.assertLess(abs(right[f][1]), 0.02, f)  # ... the plant stands it on the floor
        # after the span the leg (and the Torso height) blend back to the clip, then are the clip's own
        a, b = row["release_frames"]
        self.assertEqual(a, row["end"] + 1)
        for f in range(b + 1, bake.frames):
            self.assertLess(K.q_angle_deg(bake.local_quats["Right Leg"][f], authored.local_quats["Right Leg"][f]), 1e-6)
            self.assertLess(abs(bake.root_pos[f][1] - authored.root_pos[f][1]), 1e-9)
        steps = [K.q_angle_deg(bake.local_quats["Right Leg"][f - 1], bake.local_quats["Right Leg"][f])
                 for f in range(row["end"] + 1, b + 2)]
        self.assertLess(max(steps), 8.0)  # a blend, not a pop
        with self.assertRaisesRegex(ValueError, "overlap"):
            call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0.2, "end": 0.5},
                                                                 {"foot": "right", "start": 0.4, "end": 0.8}])
            call("solve_animation", session_id=caster)

    def test_a_walking_root_lands_each_step_ahead_on_its_own_side(self):
        def walking(s):  # the game walks the root forward a stud a second
            return CF.from_quat((0.0, 3.0, -1.0 * s), K.IDENTITY)

        scene, caster, _ = self.scene_with(caster_poses=STAND, caster_root=walking)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0, "end": 1.0},
                                                             {"foot": "left", "start": 0, "end": 1.0}])
        prog, bake, rig = self.program(caster)
        plants = {d["foot"]: d for d in bake.diagnostics if d.get("kind") == "world_plant"}
        feet = self.feet(prog, bake, rig)
        self.assertTrue(any(row["steps"] for row in plants.values()), plants)  # it walks
        for side, row in plants.items():
            self.assertEqual(row["status"], "passed", row)
            self.assertNotIn("feet_crossed", row)
            self.assertLess(row["max_leg_overlap"], 0.3, row)  # the legs used to cross 1.18 studs into each other
            for a, b in row["steps"]:  # each step lands ahead along the walk (-Z), not in toward the other foot
                self.assertLess(feet[side][b][0][2], feet[side][a][0][2] - 0.1, (side, a, b))
        for f in range(bake.frames):  # the right foot stays right of the left (the root faces -Z throughout)
            self.assertGreater(feet["right"][f][0][0] - feet["left"][f][0][0], 0.6, f)

    def test_a_turn_never_takes_both_feet_off_the_floor_at_once_for_long(self):
        def turn(s):  # 90 degrees a second: each foot takes its last steps near the plants' end
            return CF.from_quat((0.0, 3.0, 0.0), K.q_axis_angle((0, 1, 0), 0.5 * math.pi * s))

        def spin(s):  # a turn a second
            return CF.from_quat((0.0, 3.0, 0.0), K.q_axis_angle((0, 1, 0), 2 * math.pi * s))

        both = [{"foot": "right", "start": 0, "end": 1.0}, {"foot": "left", "start": 0, "end": 1.0}]
        scene, caster, _ = self.scene_with(caster_poses=WIDE, caster_root=turn)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("plant_feet_world", session_id=caster, plants=both)
        _, bake, _ = self.program(caster)
        for row in (d for d in bake.diagnostics if d.get("kind") == "world_plant"):
            self.assertFalse([r for r in row.get("both_feet_up", []) if r[1] - r[0] + 1 >= 4], row)
            self.assertFalse([w for w in row.get("failed_because", []) if "a hop" in w], row)
        # forced long steps on a fast spin cannot alternate: whenever both feet are up 4 frames running, it says so
        scene, caster, _ = self.scene_with(caster_poses=WIDE, caster_root=spin, name="spin")
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("plant_feet_world", session_id=caster, plants=[dict(p, step_frames=12) for p in both])
        _, bake, _ = self.program(caster)
        rows = [d for d in bake.diagnostics if d.get("kind") == "world_plant"]
        hops = [w for row in rows for w in row.get("failed_because", []) if "a hop" in w]
        ups = [r for row in rows for r in row.get("both_feet_up", []) if r[1] - r[0] + 1 >= 4]
        self.assertEqual(bool(hops), bool(ups), rows)

    def test_a_release_and_a_free_leg_ease_without_a_jolt_or_a_pop(self):
        scene, caster, _ = self.scene_with(caster_poses=WIDE, caster_root=turning)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        _, authored, rig = self.program(caster)
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0.1, "end": 0.6}])
        prog, bake, rig = self.program(caster)
        row = next(d for d in bake.diagnostics if d.get("kind") == "world_plant")
        a, b = row["release_frames"]
        offset = [bake.root_pos[f][1] - authored.root_pos[f][1] for f in range(bake.frames)]
        # the Torso eases back to the clip's height from where the plant left it (it used to drop 0.15 in a frame)
        self.assertLess(max(abs(offset[f] - offset[f - 1]) for f in range(row["end"], b + 2)), 0.06)
        # the free left leg, kept out of the floor, moves no faster than the clip moves it plus a little
        mine, theirs = self.feet(prog, bake, rig)["left"], self.feet(prog, authored, rig)["left"]

        def speed(track, f):
            return math.hypot(track[f][0][0] - track[f - 1][0][0], track[f][0][2] - track[f - 1][0][2]) * prog.fps

        for f in range(1, bake.frames):
            self.assertLess(speed(mine, f), speed(theirs, f) + 4.0, f)
            self.assertGreater(mine[f][1], -0.02, f)  # and not through the floor

    def test_a_plant_close_behind_another_of_the_same_foot_takes_the_foot_over_without_a_jump(self):
        scene, caster, _ = self.scene_with(caster_poses=WIDE, caster_root=turning)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0.1, "end": 0.4},
                                                             {"foot": "right", "start": 0.43, "end": 0.8}])
        prog, bake, rig = self.program(caster)
        first, second = sorted((d for d in bake.diagnostics if d.get("kind") == "world_plant"), key=lambda d: d["start"])
        self.assertEqual(first["held_through"], [first["end"] + 1, second["start"] - 1])  # it does not let go
        self.assertNotIn("release_frames", first)
        right = self.feet(prog, bake, rig)["right"]
        for f in range(first["end"] - 2, second["start"] + 6):  # round the seam the foot steps, never jumps
            self.assertLess(math.hypot(right[f][0][0] - right[f - 1][0][0], right[f][0][2] - right[f - 1][0][2]), 0.6, f)

    def test_world_plants_stand_on_the_clips_floor_without_a_context_and_refuse_held_frames_and_locks(self):
        scene, caster, victim = self.scene_with(caster_poses=STAND, pins=[GRIP])
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0, "end": 0.5}])
        _, bake, _ = self.program(caster)
        row = next(d for d in bake.diagnostics if d.get("kind") == "world_plant")
        self.assertEqual((row["status"], row["max_slide"]), ("passed", 0.0), row)
        cleared = call("set_scene_context", session_id=caster, clear=True)  # no context: the plant stays
        self.assertIn("unchanged", cleared["note"])
        self.assertEqual(len(call("get_plan", session_id=caster)["plan"]["world_plants"]), 1)
        call("plant_feet_world", session_id=caster, plants=[], clear=True)
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        with self.assertRaisesRegex(ValueError, "held_by_partner"):
            call("plant_feet_world", session_id=victim, plants=[{"foot": "right", "start": 0.2, "end": 0.4}])
        call("plant_feet_world", session_id=victim, plants=[{"foot": "right", "start": 0.0, "end": 0.28}])
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("lock_feet", session_id=caster, spans=[{"foot": "left", "from_beat": "pose_0", "to_beat": "pose_1"}])
        with self.assertRaisesRegex(ValueError, "foot lock"):
            call("plant_feet_world", session_id=caster, plants=[{"foot": "left", "start": 0.0, "end": 0.5}])

    def test_a_declared_lock_reports_its_world_slide(self):
        scene, caster, _ = self.scene_with(caster_poses=STAND, caster_root=turning)
        call("lock_feet", session_id=caster, spans=[{"foot": "right", "from_beat": "pose_0", "to_beat": "pose_1"}])
        before = call("critique_motion", session_id=caster)
        self.assertFalse([f for f in before["findings"] if f["gate"] == "declared_foot_contacts"])
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        after = call("critique_motion", session_id=caster)
        found = [f for f in after["findings"] if f["gate"] == "declared_foot_contacts"]
        self.assertTrue(found and "slides" in found[0]["message"], after["findings"])


class RootDynamics(ContextBase):
    def offsets(self, sid, joint):
        prog, bake, rig = self.program(sid)
        bare = Program.from_dict(prog.to_dict())
        bare.polish = {}
        engine = FallbackEngine()
        engine.new_scene(rig.raw, prog.fps)
        engine.solve(bare)
        authored = engine.bake()
        return [K.q_angle_deg(a, b) for a, b in zip(bake.local_quats[joint], authored.local_quats[joint])], bake, authored

    def test_the_game_root_drives_the_springs_and_only_joint_rotations_change(self):
        scene, caster, _ = self.scene_with(caster_poses=STAND, caster_root=whirling)
        call("set_polish", session_id=caster, overlap=0.6)
        still, _, _ = self.offsets(caster, "Right Arm")
        self.assertLess(max(still), 1e-6)  # a body standing still keeps its pose: nothing drives the springs
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        swung, bake, authored = self.offsets(caster, "Right Arm")
        self.assertGreater(max(swung), 3.0)  # the whirl drags the arms
        self.assertEqual(bake.root_pos, authored.root_pos)  # the root joint's offset never moves
        call("set_polish", session_id=caster, root_dynamics=False)
        off, _, _ = self.offsets(caster, "Right Arm")
        self.assertLess(max(off), 1e-6)

    def test_legs_swing_only_inside_airborne_and_held_spans(self):
        scene, caster, _ = self.scene_with(caster_poses=STAND, caster_root=whirling)
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("set_polish", session_id=caster, overlap=0.8)
        call("set_span_tags", session_id=caster, tags=[{"tag": "airborne", "start": 0.4, "end": 0.7}])
        legs, _, _ = self.offsets(caster, "Right Leg")
        a, b = 24, 42
        self.assertLess(max(legs[:a] + legs[b + 1:]), 1e-6)  # both edges: nothing outside the span
        self.assertGreater(max(legs[a:b + 1]), 1.0)

    def test_protect_markers_names_any_marker(self):
        sid = self.session("Swing", [
            {"time": 0, "body": {"pelvis": {"turn": -60}}},
            {"time": 0.3, "body": {"pelvis": {"turn": 60}}},
            {"time": 0.6, "body": {"pelvis": {"turn": -60}}},
            {"time": 1.0, "body": {"pelvis": {"turn": 0}}}])
        call("add_markers", session_id=sid, markers=[{"at_beat": "pose_2", "name": "Grab"}])
        call("set_polish", session_id=sid, overlap=0.8)
        loose, _, _ = self.offsets(sid, "Right Arm")
        call("set_polish", session_id=sid, protect_markers=["Grab"])
        kept, _, _ = self.offsets(sid, "Right Arm")
        self.assertGreater(loose[36], 0.5)
        self.assertLess(kept[36], 1e-6)  # on its authored path at the protected marker
        # around the window the protection fades the capped swing in and out: no frame jumps toward the cap
        steps = [abs(kept[f] - kept[f - 1]) for f in range(24, 48)]
        self.assertLess(max(steps), 0.3 * 12.0, steps)
        with self.assertRaises(ValueError):
            call("set_polish", session_id=sid, protect_markers="Grab")


class PartnerTargets(ContextBase):
    def test_a_pinned_actors_own_edit_stales_its_partner_target(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        hold = {"id": "hold", "kind": "position", "chain": "arm_l", "from_beat": "pose_0", "to_beat": "pose_1",
                "target_partner": {"actor": "caster", "point": "Right ArmTip", "offset": [0, 0.2, 0]}}
        call("set_object_constraints", session_id=victim, objects={}, constraints=[hold])
        call("solve_animation", session_id=victim)
        status = call("get_session_status", session_id=victim)
        self.assertFalse(status["scene_context"]["stale"], status["scene_context"])
        # the pinned head turns: the game derives the victim's root from it, so the target's root moved;
        # straight after the edit (before a solve can measure it) the pose change already shows
        edited = call("edit_pose", session_id=victim, expected_revision=status["revision"], beat_id="pose_1",
                      joints={"Head": [35, 0, 15]})
        early = edited["scene_context"]
        self.assertTrue(early["stale"], early)
        self.assertIn("solve to measure", next(row for row in early["changed"] if row["what"] == "own pose")["note"])
        call("solve_animation", session_id=victim)
        stale = call("get_session_status", session_id=victim)["scene_context"]
        self.assertTrue(stale["stale"], stale)
        own = next(row for row in stale["changed"] if row["what"] == "own pose")
        self.assertGreater(own["moved"], 0.05)
        self.assertIn("set_object_constraints", stale["refresh"])
        # re-taking the target (as the refresh says) measures it against the root the edit gives
        call("set_object_constraints", session_id=victim, objects={}, constraints=[hold])
        self.assertFalse(call("get_session_status", session_id=victim)["scene_context"]["stale"])  # before a solve too
        call("solve_animation", session_id=victim)
        self.assertFalse(call("get_session_status", session_id=victim)["scene_context"]["stale"])

    def test_a_scene_that_pins_the_clip_still_takes_the_target_against_the_sessions_own_pose(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        revisions = {"C_Move": call("get_session_status", session_id=caster)["revision"],
                     "V_Hang": call("get_session_status", session_id=victim)["revision"]}
        pinned = call("update_scene", scene_id=scene["scene_id"], clips=revisions)
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        hold = {"id": "hold", "kind": "position", "chain": "arm_l", "from_beat": "pose_0", "to_beat": "pose_1",
                "target_partner": {"actor": "caster", "point": "Right ArmTip", "offset": [0, 0.2, 0]}}
        call("set_object_constraints", session_id=victim, objects={}, constraints=[hold])
        status = call("get_session_status", session_id=victim)
        call("edit_pose", session_id=victim, expected_revision=status["revision"], beat_id="pose_1",
             joints={"Head": [35, 0, 15]})
        call("solve_animation", session_id=victim)
        self.assertTrue(call("get_session_status", session_id=victim)["scene_context"]["stale"])
        out = call("set_object_constraints", session_id=victim, objects={}, constraints=[hold])
        call("solve_animation", session_id=victim)
        self.assertFalse(call("get_session_status", session_id=victim)["scene_context"]["stale"])
        # the target follows the victim's edited pose (the scene's pinned revision is the old one) ...
        obj = call("get_plan", session_id=victim)["plan"]["objects"][next(iter(out["partner_targets"]))]
        record = SC.load_scene(scene["scene_id"])
        self.assertEqual(record["revision"], pinned["scene_revision"])
        poser = SC.ScenePoser(record, {"V_Hang": "latest"})
        for key in obj["keys"][::15]:
            poses = poser.pose(key["time"])
            world = poses["caster"].point("Right Arm", (0.5, -1.3, 0))
            expected = K.vadd(poses["victim"].root.point_to_object(world), (0, 3, 0))
            self.assertLess(K.vdist(tuple(key["position"]), expected), 1e-5)
        # ... and the caster's stays the scene's pinned revision
        self.assertEqual(obj["partner"]["clips"]["C_Move"]["revision"], revisions["C_Move"])

    def test_a_hand_a_scene_pins_gets_no_turning_fix_even_without_a_context(self):
        reach = [{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}},
                 {"id": "b", "time": 0.4, "body": {"right_hand": {"at": [0.3, 3.0, -0.4]}}},
                 {"id": "c", "time": 0.8, "body": {"right_hand": {"at": [0.3, 3.0, -0.4]}}},
                 {"id": "d", "time": 1.2, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}}]
        scene, caster, _ = self.scene_with(caster_poses=reach)  # no pins yet

        def note():
            report = call("critique_motion", session_id=caster, verbose=True)
            return next(n for n in report["craft"]["notes"] if n["principle"] == "self_collision"), report

        free, report = note()
        fix = free["fix"]
        self.assertIn("clear_self_collision", report["available_fixes"])
        call("update_scene", scene_id=scene["scene_id"], pins=[GRIP])  # the right hand now holds the victim
        held, report = note()  # the session has no scene context of its own: the scene says what it holds
        self.assertNotIn("fix", held)
        self.assertNotIn("clear_self_collision", report["available_fixes"])
        self.assertIn("holds pin 'grip' (victim Head) in scene ctx", held["edit"])
        with self.assertRaisesRegex(ValueError, "clear_self_collision refused: the right hand holds pin 'grip'"):
            call("repair_animation", session_id=caster, fixes=[fix])  # a fix taken before is checked again
        self.assertEqual(call("get_plan", session_id=caster)["plan"]["pose_layers"], [])

    def test_a_turning_fix_is_checked_against_the_clip_it_was_made_for_and_every_scenes_pins(self):
        reach = [{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}},
                 {"id": "b", "time": 0.4, "body": {"right_hand": {"at": [0.3, 3.0, -0.4]}}},
                 {"id": "c", "time": 0.8, "body": {"right_hand": {"at": [0.3, 3.0, -0.4]}}},
                 {"id": "d", "time": 1.2, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}}]
        scene, caster, _ = self.scene_with(caster_poses=reach)  # no pins

        def note():
            report = call("critique_motion", session_id=caster, verbose=True)
            return next(n for n in report["craft"]["notes"] if n["principle"] == "self_collision")

        fix = note()["fix"]
        self.assertIn("source_hash", fix["args"])
        # narrowing the frames a fix names does not hide the frames its layer turns from a pin
        call("load_game_context", path=str(Path(self.temp.name) / "ctx.json"),
             actors={"caster": ["C_Move"], "victim": ["V_Hang"]}, pins=[GRIP], name="other")
        held = sorted(f for a, b in GRIP["spans"] for f in range(round(a * 60), round(b * 60) + 1))
        narrowed = dict(fix, args=dict(fix["args"], frames=[held[-1] + 10, held[-1] + 12]))
        with self.assertRaisesRegex(ValueError, "clear_self_collision refused: the right hand holds pin 'grip'"):
            call("repair_animation", session_id=caster, fixes=[narrowed])
        # a session with a context of its own (the scene without pins) still honours the other scene's pin
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        self.assertNotIn("fix", note())
        # a fix worked out on an earlier version of the clip is refused, whatever it would hold
        call("set_scene_context", session_id=caster, clear=True)
        status = call("get_session_status", session_id=caster)
        call("edit_pose", session_id=caster, expected_revision=status["revision"], beat_id="a",
             joints={"Head": [10, 0, 0]})
        with self.assertRaisesRegex(ValueError, "earlier version of this clip"):
            call("repair_animation", session_id=caster, fixes=[fix])
        self.assertEqual(call("get_plan", session_id=caster)["plan"]["pose_layers"], [])

    def test_partner_landmark_becomes_a_track_in_this_actors_frame_and_cycles_are_refused(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        grab = {"id": "grab", "kind": "position", "chain": "arm_l", "from_beat": "pose_0", "to_beat": "pose_2",
                "target_partner": {"actor": "victim", "point": "HeadTip"}}
        with self.assertRaisesRegex(ValueError, "cycle"):
            call("set_object_constraints", session_id=caster, objects={}, constraints=[grab])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        hold = {"id": "hold", "kind": "position", "chain": "arm_l", "from_beat": "pose_0", "to_beat": "pose_1",
                "target_partner": {"actor": "caster", "point": "Right ArmTip", "offset": [0, 0.2, 0]}}
        out = call("set_object_constraints", session_id=victim, objects={}, constraints=[hold])
        name = next(iter(out["partner_targets"]))
        plan = call("get_plan", session_id=victim)["plan"]
        obj = plan["objects"][name]
        self.assertEqual(obj["partner"]["clips"]["C_Move"]["session_id"], caster)
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        for key in obj["keys"][::15]:
            s = key["time"]
            poses = poser.pose(s)
            world = poses["caster"].point("Right Arm", (0.5, -1.3, 0))  # ArmTip + 0.2 up the arm
            expected = K.vadd(poses["victim"].root.point_to_object(world), (0, 3, 0))
            self.assertLess(K.vdist(tuple(key["position"]), expected), 1e-5)
        # the partner moving on makes the target stale; refreshing re-reads it
        c = call("get_session_status", session_id=caster)
        call("edit_pose", session_id=caster, expected_revision=c["revision"], beat_id="pose_1",
             body={"pelvis": {"turn": 40}})
        self.assertTrue(call("get_session_status", session_id=victim)["scene_context"]["stale"])


class Sockets(ContextBase):
    def test_hand_socket_composes_with_the_root_and_the_luau_sampler_matches_python(self):
        from animation_mcp import sockets as SK

        sid = self.session("Reach", [
            {"time": 0, "body": {"right_hand": {"at": [1.2, 4.2, -1.4]}}},
            {"time": 0.5, "body": {"pelvis": {"turn": 30}, "right_hand": {"at": [0.4, 5.0, -1.6]}}},
            {"time": 1.0, "body": {"right_hand": {"at": [1.6, 3.4, -1.0]}}}])
        out = call("export_socket_tracks", session_id=sid, landmarks=["Right ArmTip", "Head"])
        data = json.loads(Path(out["json"]).read_text())
        session = api.registry.resolve(sid)
        bake, rig = session.bake, session.lib.rig(session.plan.rig)
        hrp = CF.from_quat((5, 3, -2), K.q_axis_angle((0, 1, 0), 0.7))
        for f in (0, 17, 44, bake.frames - 1):
            pose = {j: bake.local_quats[j][f] for j in bake.joints}
            pos, rot = world_transforms(rig, pose, bake.root_pos[f])
            truth = hrp.point(K.vsub(K.vadd(pos["Right Arm"], K.qrot(rot["Right Arm"], (0.5, -1.5, 0))), (0, 3, 0)))
            p, q = SK.sample(data, "Right ArmTip", f / 60)
            self.assertLess(K.vdist(hrp.point(p), truth), 1e-5)
        with self.assertRaises(ValueError):
            call("export_socket_tracks", session_id=sid, landmarks=["Tail"])
        if not LUNE:
            self.skipTest("Lune is not installed")
        times = [0.0, 0.1234, 0.5, 0.77, 1.0, 2.0, -1.0]
        harness = Path(self.temp.name) / "sockets_check.luau"
        harness.write_text(LUNE_HARNESS, encoding="utf-8")
        args = Path(self.temp.name) / "args.json"
        args.write_text(json.dumps(dict(module=out["luau"], names=["Right ArmTip", "Head"], times=times)))
        result = subprocess.run([LUNE, "run", str(harness), str(args)], capture_output=True, text=True,
                                encoding="utf-8", timeout=60, cwd=self.temp.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = json.loads(result.stdout)
        worst = 0.0
        for name in ("Right ArmTip", "Head"):
            for t, comps in zip(times, rows[name]):
                p, q = SK.sample(data, name, t)
                mine = CF.from_quat(p, q).components()
                worst = max(worst, max(abs(a - b) for a, b in zip(comps, mine)))
        self.assertLess(worst, 1e-3)


LUNE_HARNESS = r'''
local roblox = require("@lune/roblox")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local process = require("@lune/process")
local args = serde.decode("json", fs.readFile(process.args[1]))
local env = setmetatable({ CFrame = roblox.CFrame }, { __index = _G })
local Sockets = luau.load(fs.readFile(args.module), { debugName = "Sockets", environment = env })()
local out = {}
for _, name in args.names do
	local rows = {}
	for _, t in args.times do
		table.insert(rows, { Sockets.sample(name, t):GetComponents() })
	end
	out[name] = rows
end
print(serde.encode("json", out))
'''


class Markers(ContextBase):
    def test_update_and_remove_markers(self):
        sid = self.session("Marks", STAND + [])
        call("add_markers", session_id=sid, markers=[{"at_beat": "pose_0", "name": "SFX", "value": "a"},
                                                     {"at_beat": "pose_0", "name": "SFX", "value": "b"},
                                                     {"at_beat": "pose_1", "name": "Hit"}])
        out = call("update_marker", session_id=sid, at_beat="pose_0", name="SFX", occurrence=1,
                   new_at_beat="pose_1", new_value="c", new_offset=0.05)
        self.assertEqual(out["updated"], "SFX@pose_1+0.05s=c")
        with self.assertRaisesRegex(ValueError, "no marker"):
            call("update_marker", session_id=sid, at_beat="pose_0", name="VFX")
        with self.assertRaisesRegex(ValueError, "no marker"):
            call("remove_markers", session_id=sid, markers=[{"at_beat": "pose_1", "name": "Hit"},
                                                            {"at_beat": "pose_1", "name": "Nope"}])
        self.assertEqual(len(call("get_plan", session_id=sid)["plan"]["markers"]), 3)  # nothing removed
        out = call("remove_markers", session_id=sid, markers=[{"at_beat": "pose_1", "name": "Hit"}])
        self.assertEqual(out["removed"], ["Hit@pose_1+0.0s"])
        self.assertEqual(out["markers"], ["SFX@pose_0+0.0s=a", "SFX@pose_1+0.05s=c"])


class EnginesAgree(ContextBase):
    def test_blender_transport_bakes_the_same_context_features(self):
        scene, caster, victim = self.scene_with(caster_poses=STAND, caster_root=turning, pins=[GRIP])
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        call("set_polish", session_id=caster, overlap=0.6)
        call("plant_feet_world", session_id=caster, plants=[{"foot": "right", "start": 0, "end": 1.0},
                                                             {"foot": "left", "start": 0, "end": 1.0}])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        call("set_object_constraints", session_id=victim, objects={}, constraints=[
            {"id": "hold", "kind": "position", "chain": "arm_l", "from_beat": "pose_0", "to_beat": "pose_1",
             "target_partner": {"actor": "caster", "point": "Right ArmTip"}}])
        call("set_polish", session_id=victim, overlap=0.6)
        for sid in (caster, victim):
            with self.subTest(session=sid):
                prog, expected, rig = self.program(sid)
                engine = object.__new__(BlenderEngine)
                engine._rig_profile, engine._fps = rig.raw, prog.fps
                sent = {}
                engine.call = lambda command, **kw: sent.update(command=command, **kw) or {}
                engine.solve(Program.from_dict(prog.to_dict()))
                self.assertFalse(sent["program"].get("world_plants") or sent["program"].get("context") or sent["program"]["polish"])
                replay = FallbackEngine()
                replay.new_scene(rig.raw, prog.fps)
                replay.solve(Program.from_dict(sent["program"]))
                actual = replay.bake()
                worst = max(K.q_angle_deg(a, b) for j in expected.joints
                            for a, b in zip(actual.local_quats[j], expected.local_quats[j]))
                self.assertLess(worst, 1e-4)
                self.assertLess(max(K.vdist(a, b) for a, b in zip(actual.root_pos, expected.root_pos)), 1e-9)


class HeldFramesThroughTheGameCamera(ContextBase):
    def test_critique_checks_slow_motion_holds_within_budget(self):
        scene, caster, victim = self.scene_with(pins=[dict(GRIP, spans=[[0.3, 0.9]])])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        report = call("critique_motion", session_id=victim)
        holds = report["scene_holds"]
        self.assertEqual({w["window"] for w in holds["windows"]}, {"grab", "catch"})
        for window in holds["windows"]:
            self.assertLessEqual(len(window["frames"]), 6)
            self.assertTrue(window["frames"])
        self.assertLess(holds["seconds"], 10.0)
        self.assertIn("scene_readability", report["applicable_checks"])
        grip_rows = [r for w in holds["windows"] for r in w["frames"] if r.get("contacts")]
        self.assertTrue(grip_rows)  # the catch hold is inside the pin: the grip is measured there
        flagged = [f for f in report["findings"] if f["gate"] == "scene_readability"]
        self.assertEqual(len([f for f in flagged if f["severity"] == "warn"]), len(holds["flags"]))


class SelfCollisionAnchors(ContextBase):
    def test_a_limb_holding_a_pin_gets_no_automatic_self_collision_fix(self):
        # the caster's hand drives into its own head while it holds the victim's head (the grip)
        poses = [{"time": 0, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}},
                 {"time": 0.3, "body": {"right_hand": {"at": [0.25, 4.45, -0.3]}}},
                 {"time": 0.6, "body": {"right_hand": {"at": [0.25, 4.45, -0.3]}}},
                 {"time": 1.0, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}}]
        scene, caster, _ = self.scene_with(caster_poses=poses, pins=[GRIP])

        def note():
            report = call("critique_motion", session_id=caster, verbose=True)
            return next(n for n in report["craft"]["notes"]
                        if n["principle"] == "self_collision" and n["parts"] == ["Right Arm", "Head"])
        alone = note()  # without a context of its own, the scene that plays this clip says what the hand holds
        self.assertNotIn("fix", alone)
        self.assertIn("holds pin 'grip' (victim Head) in scene ctx", alone["edit"])
        call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
        held = note()
        self.assertNotIn("fix", held)  # turning the arm would move the victim's head with it
        self.assertIn("holds pin 'grip' (victim Head)", held["edit"])


if __name__ == "__main__":
    unittest.main()
