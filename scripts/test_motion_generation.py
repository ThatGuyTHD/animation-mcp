"""Text-to-motion jobs run out of process and leave a receipt; the suite uses a stand-in runner, never the GPU."""
import json
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from animation_mcp import motion_generation as G

RUNNER = textwrap.dedent('''
    import json, sys
    from pathlib import Path
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if "explode" in job["prompt"]:
        print("CUDA out of memory (pretend)", file=sys.stderr)
        sys.exit(3)
    files = []
    for seed in job["seeds"]:
        path = Path(job["out_dir"]) / f"{job['name']}_{seed}.fbx"
        if "forget" not in job["prompt"]:
            path.write_bytes(b"Kaydara FBX Binary  stand-in")
        files.append(dict(seed=seed, fbx=str(path), frames=round(job["duration"] * 30)))
    print("progress noise")
    print(json.dumps(dict(schema="hy-motion-result/1", prompt=job["prompt"], fps=30, files=files,
                          seconds=dict(load_model=0, encode_text=0, generate=0), game_style=job["game_style"])))
''')


class MotionGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        (root / "runner.py").write_text(RUNNER, encoding="utf-8")
        self.outputs = root / "outputs"
        patcher = patch.dict(os.environ, {"ANIMMCP_MOTION_GENERATOR_PYTHON": sys.executable,
                                          "ANIMMCP_MOTION_GENERATOR_SCRIPT": str(root / "runner.py"),
                                          "ANIMMCP_MOTION_OUTPUT_DIR": str(self.outputs)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_job(self, prompt, **options):
        receipt = G.submit(prompt, **options)
        return G.status(receipt["job_id"], wait_seconds=60)

    def test_a_job_returns_one_clip_per_seed_and_survives_as_a_receipt(self):
        done = self.run_job("A person  steps forward and\nthrows a punch.", duration=2.5, seeds=[7, 8], name="lunge punch")
        self.assertEqual(done["status"], "complete")
        self.assertEqual(done["prompt"], "A person steps forward and throws a punch.")
        report = G.report(done)
        self.assertEqual([c["seed"] for c in report["clips"]], [7, 8])
        for clip in report["clips"]:
            self.assertTrue(Path(clip["path"]).is_file())
            self.assertEqual(Path(clip["path"]).parent.name, done["job_id"])
        self.assertTrue(report["clips"][0]["path"].endswith("lunge_punch_7.fbx"))
        self.assertIn("adopt_generated_motion", report["next"])
        # Read again as a later call (or a restarted client) would.
        self.assertEqual(G.report(G.status(done["job_id"]))["clips"], report["clips"])
        self.assertEqual(json.loads((Path(done["directory"]) / "job.json").read_text())["game_style"], False)

    def test_random_seeds_differ_within_a_job(self):
        done = self.run_job("A person waves.", count=5)
        seeds = [c["seed"] for c in G.report(done)["clips"]]
        self.assertEqual((len(seeds), len(set(seeds))), (5, 5))

    def test_a_failing_generator_reports_its_last_words(self):
        failed = self.run_job("A person will explode.")
        self.assertEqual((failed["status"], failed["exit_code"]), ("failed", 3))
        report = G.report(failed)
        self.assertIn("CUDA out of memory", report["error"])
        self.assertNotIn("clips", report)
        self.assertTrue(Path(report["log"]).is_file())

    def test_a_result_that_names_missing_files_is_a_failure(self):
        failed = self.run_job("A person will forget the files.")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("missing files", failed["error"])

    def test_requests_the_model_cannot_follow_are_refused_before_starting(self):
        bad = [dict(prompt=" "), dict(prompt="A person " + "walks " * 70), dict(prompt="A person walks.", duration=0.2),
               dict(prompt="A person walks.", duration=True), dict(prompt="A person walks.", count=0),
               dict(prompt="A person walks.", seeds=[1, 1]), dict(prompt="A person walks.", seeds=[1.5]),
               dict(prompt="A person walks.", seeds=[])]
        for options in bad:
            with self.subTest(options=str(options)[:60]), self.assertRaises(ValueError):
                G.submit(options.pop("prompt"), **options)
        self.assertFalse(self.outputs.exists() and any(self.outputs.iterdir()))

    def test_job_ids_are_checked_and_unknown_jobs_named(self):
        for bad in ("../x", "abc", "g" * 32):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Invalid job_id"):
                G.status(bad)
        with self.assertRaisesRegex(ValueError, "Unknown motion job"):
            G.status("0" * 32)

    def test_a_missing_install_says_what_to_do(self):
        with patch.dict(os.environ, {"ANIMMCP_MOTION_GENERATOR_SCRIPT": str(Path(self.temp.name) / "none.py")}):
            with self.assertRaisesRegex(ValueError, "No local motion generator.*adopt_generated_motion"):
                G.submit("A person walks.")

    def test_the_tools_are_registered(self):
        from animation_mcp import server
        names = {tool.name for tool in server.mcp._tool_manager.list_tools()}
        self.assertLessEqual({"generate_motion", "get_motion_job", "adopt_generated_motion"}, names)


if __name__ == "__main__":
    unittest.main()
