"""M8 acceptance on the user's reference clip: runs only when ANIMMCP_VIDEO_REFERENCE names a JSON file

    {"source": "clip.landmarks.json",       # or the video, once an estimator is installed;
                                            # a relative path is taken beside this file
     "eye_keys": [0, 14, 22, 34, 52],       # the video frames marked by eye as key poses
     "camera_pitch": 0, "start": null, "end": null}   # optional, as import_video_reference takes them

The brief's acceptance, measured here rather than taken from the tool's own report:
  - every detected key time (a key, or where a hold ends) lies within 2 frames of an eye mark, and every
    eye-marked key has a key time within 2 frames (both ways: nothing missed, nothing invented);
  - at every key, every R6 limb's length axis lies within 25 deg of the estimator's limb (shoulder to
    wrist, hip to ankle) at that video frame, from the solved pose;
  - the sheet reads as the same poses: it is copied out with the report for a person to look at.
The clip stays out of this repository. ANIMMCP_ACCEPTANCE_OUT keeps the report and the sheet
(default: an m8_acceptance folder beside the config).
"""

import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

CONFIG = os.environ.get("ANIMMCP_VIDEO_REFERENCE")
EYE_FRAMES = 2       # frames: how far a key time may be from an eye mark
LIMB_DEGREES = 25.0  # degrees: how far an R6 limb may lie from the estimator's


@unittest.skipUnless(CONFIG, "set ANIMMCP_VIDEO_REFERENCE to the reference clip's acceptance config to run it")
class VideoReferenceAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from animation_mcp import kinematics as K
        from animation_mcp import server as api
        from animation_mcp import video_reference as VR
        from animation_mcp.body_pose import anatomy
        from animation_mcp.geometry import world_transforms
        from test_game_context import call

        config_path = Path(CONFIG)
        cls.config = json.loads(config_path.read_text(encoding="utf-8"))
        source = Path(cls.config["source"])
        source = source if source.is_absolute() else config_path.parent / source
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) / "m8" if out else config_path.parent / "m8_acceptance"
        cls.out.mkdir(parents=True, exist_ok=True)
        cls.temp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": cls.temp.name + "/state",
                                          "ANIMMCP_EXPORT_DIR": cls.temp.name + "/exports"})
        cls.env.start()
        api.registry.shutdown()
        api.registry.live.clear()
        args = {k: cls.config[k] for k in ("camera_pitch", "start", "end", "smoothing", "min_gap", "prominence")
                if cls.config.get(k) is not None}
        cls.result = json.loads(call("import_video_reference", source=str(source), engine="fallback", **args)[1])
        sid = cls.result["session_id"]
        call("solve_animation", session_id=sid)
        session = api.registry.live[sid]
        rig = session.lib.rig("r6_classic")
        parts = {k: limb.joints[0] for k, limb in anatomy(rig).limbs.items()}
        # the estimator's landmarks as the tool used them (trimmed and levelled); bridged points are not its own
        track = VR.read_track(json.loads(Path(cls.result["files"]["landmarks"]).read_text(encoding="utf-8")))
        first = cls.result["frames_used"][0]
        bridged = {(name, f) for name, spans in cls.result["bridged"].items() for a, b in spans
                   for f in range(a, b + 1)}
        facing = K.q_axis_angle((0.0, 1.0, 0.0), math.radians(cls.result["facing_deg"]))
        rows = []
        for key in cls.result["keys"]:
            f = session.program.beat_frames[key["id"]]
            _, rot = world_transforms(rig, {j: session.bake.local_quats[j][f] for j in session.bake.joints},
                                      session.bake.root_pos[f])
            frame = track["frames"][key["frame"] - first]
            limbs = {}
            for limb, (a, b) in VR.LIMBS.items():
                pa, pb = VR.point(frame, a), VR.point(frame, b)
                if pa is None or pb is None or (a, key["frame"]) in bridged or (b, key["frame"]) in bridged:
                    continue
                axis = K.qrot(rot[parts[limb]], VR.long_axis(rig, parts[limb]))
                wanted = K.qrot(facing, K.vnorm(K.vsub(pb, pa)))
                limbs[limb] = round(math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(K.vnorm(axis), wanted))))), 1)
            rows.append(dict(frame=key["frame"], id=key["id"], limb_deg=limbs, tool_limb_deg=key["limb_error_deg"]))
        eye = sorted(cls.config["eye_keys"])
        times = cls.result["key_times"]
        cls.offsets = {e: min(times, key=lambda t: abs(t - e)) - e for e in eye}
        cls.rows = rows
        sheet = cls.out / "sheet.png"
        shutil.copy2(cls.result["files"]["sheet"], sheet)
        worst = max((max(r["limb_deg"].values()) for r in rows if r["limb_deg"]), default=None)
        cls.report = dict(source=str(source), eye_keys=eye, key_times=times, eye_offsets=cls.offsets,
                          extra_key_times=[t for t in times if all(abs(t - e) > EYE_FRAMES for e in eye)],
                          keys=rows, worst_limb_deg=worst, holds={k["frame"]: k["hold_until"]
                                                                  for k in cls.result["keys"] if "hold_until" in k},
                          notes=cls.result["notes"], jitter_mm=cls.result.get("jitter_mm"),
                          passes=dict(keys=all(abs(o) <= EYE_FRAMES for o in cls.offsets.values()),
                                      key_times=all(any(abs(t - e) <= EYE_FRAMES for e in eye) for t in times),
                                      limbs=worst is not None and worst <= LIMB_DEGREES),
                          sheet=str(sheet), sheet_check="look: does each R6 pose read as the video frame beside it?")
        (cls.out / "m8_acceptance.json").write_text(json.dumps(cls.report, indent=1), encoding="utf-8")
        print(f"\nM8 acceptance report: {cls.out / 'm8_acceptance.json'}\nsheet to look at: {sheet}")

    @classmethod
    def tearDownClass(cls):
        from animation_mcp import server as api

        api.registry.shutdown()
        api.registry.live.clear()
        cls.env.stop()
        cls.temp.cleanup()

    def test_key_times_lie_within_two_frames_of_the_eye_marks(self):
        far = {e: o for e, o in self.offsets.items() if abs(o) > EYE_FRAMES}
        self.assertFalse(far, f"eye marks without a key time within {EYE_FRAMES} frames (mark: offset): {far}")

    def test_every_detected_key_time_lies_within_two_frames_of_an_eye_mark(self):
        extra = self.report["extra_key_times"]
        self.assertFalse(extra, f"key times with no eye mark within {EYE_FRAMES} frames: {extra}")

    def test_r6_limbs_lie_within_25_degrees_of_the_estimators(self):
        self.assertTrue(all(r["limb_deg"] for r in self.rows), "a key without a single limb to compare")
        off = {r["frame"]: {k: v for k, v in r["limb_deg"].items() if v > LIMB_DEGREES} for r in self.rows}
        self.assertFalse({k: v for k, v in off.items() if v}, f"limbs more than {LIMB_DEGREES} deg off")

    def test_the_sheet_is_out_for_a_look(self):
        self.assertTrue(Path(self.report["sheet"]).is_file())


if __name__ == "__main__":
    unittest.main()
