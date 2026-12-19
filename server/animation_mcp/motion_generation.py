"""Text-to-motion through a generator that runs in its own process and Python environment.

The server never imports the model or its libraries. A job is a folder with the request, the
generator's log and its result, so a finished generation survives a client timeout or a server restart.
"""
from __future__ import annotations
import json
import os
import random
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .sessions import atomic_json

PROMPTING = (
    "English, one subject, written as 'A person ...', under 60 words, describing what the limbs and torso do "
    "in order ('steps forward and throws a right straight punch, then pulls the fist back'). One or two actions "
    "per prompt. Not understood: animals or creatures, emotions and looks, scenery, objects and cameras, two "
    "people interacting, seamless loops, moving in place."
)
_active: dict[str, subprocess.Popen] = {}
_guard = threading.RLock()


def generator():
    """Where the local generator lives: its Python, its runner script and its output folder.

    ANIMMCP_HYMOTION_DIR is an HY-Motion install laid out as <dir>/.venv, <dir>/tools/generate_motion.py and
    <dir>/outputs. The three ANIMMCP_MOTION_GENERATOR_* / ANIMMCP_MOTION_OUTPUT_DIR variables override one piece
    each (any runner that reads the same job file and prints the same result works)."""
    home = Path(os.environ.get("ANIMMCP_HYMOTION_DIR") or r"C:\AI\HY-Motion")
    python = Path(os.environ.get("ANIMMCP_MOTION_GENERATOR_PYTHON") or home / ".venv" / "Scripts" / "python.exe")
    script = Path(os.environ.get("ANIMMCP_MOTION_GENERATOR_SCRIPT") or home / "tools" / "generate_motion.py")
    outputs = Path(os.environ.get("ANIMMCP_MOTION_OUTPUT_DIR") or home / "outputs")
    if not python.is_file() or not script.is_file():
        raise ValueError(
            "No local motion generator is installed here. Expected an HY-Motion install at "
            f"{home} (set ANIMMCP_HYMOTION_DIR to another one). Clips from any other source still work with "
            "adopt_generated_motion."
        )
    return python, script, outputs


def _directory(job_id):
    if len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Invalid job_id")
    return generator()[2] / job_id


def _receipt(directory):
    return json.loads((directory / "receipt.json").read_text(encoding="utf-8"))


def submit(prompt, *, duration=3.0, seeds=None, count=4, game_style=False, name=None, cfg_scale=None,
           steps=None, timeout_seconds=900):
    prompt = " ".join(str(prompt).split())
    if not prompt:
        raise ValueError("Describe the motion: " + PROMPTING)
    if len(prompt.split()) > 60:
        raise ValueError(f"The prompt has {len(prompt.split())} words; the model follows up to about 60. "
                         "Split a longer action into two clips.")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0.7 <= duration <= 12:
        raise ValueError("duration is 0.7 to 12 seconds")
    if seeds is None:
        if type(count) is not int or not 1 <= count <= 8:
            raise ValueError("count is 1 to 8 variations")
        seeds = random.SystemRandom().sample(range(10000), count)  # never the same one twice
    if (not isinstance(seeds, list) or not 1 <= len(seeds) <= 8 or len(set(seeds)) != len(seeds)
            or any(type(s) is not int or not 0 <= s < 2**31 for s in seeds)):
        raise ValueError("seeds is a list of 1 to 8 different whole numbers")
    if not 30 <= timeout_seconds <= 3600:
        raise ValueError("timeout_seconds is 30 to 3600")
    python, script, outputs = generator()
    job_id = uuid.uuid4().hex
    directory = outputs / job_id
    directory.mkdir(parents=True)
    clip = "".join(c if c.isalnum() or c in "-_" else "_" for c in (name or "motion"))[:60] or "motion"
    job = dict(prompt=prompt, duration=float(duration), seeds=seeds, game_style=bool(game_style),
               out_dir=str(directory), name=clip)
    if cfg_scale is not None:
        job["cfg_scale"] = float(cfg_scale)
    if steps is not None:
        job["steps"] = int(steps)
    atomic_json(directory / "job.json", job)
    receipt = dict(schema="animmcp-motion-job/1", job_id=job_id, status="running", prompt=prompt,
                   duration=float(duration), seeds=seeds, game_style=bool(game_style), name=clip,
                   directory=str(directory), log=str(directory / "log.txt"), started_at=time.time(),
                   timeout_seconds=timeout_seconds)
    atomic_json(directory / "receipt.json", receipt)
    log = (directory / "log.txt").open("w", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen([str(python), str(script), str(directory / "job.json")], stdout=subprocess.PIPE,
                               stderr=log, stdin=subprocess.DEVNULL, cwd=str(script.parent), text=True,
                               encoding="utf-8", creationflags=flags)
    with _guard:
        _active[job_id] = process

    def finish():
        try:
            stdout, _ = process.communicate(timeout=timeout_seconds)
            outcome = dict(status="complete" if process.returncode == 0 else "failed", exit_code=process.returncode)
            if process.returncode == 0:
                result = json.loads(stdout.strip().splitlines()[-1])
                missing = [f["fbx"] for f in result["files"] if not Path(f["fbx"]).is_file()]
                if missing:
                    outcome = dict(status="failed", exit_code=0, error=f"result names missing files: {missing}")
                else:
                    outcome["result"] = result
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            outcome = dict(status="timed_out", exit_code=None)
        except Exception as error:  # an unreadable result is a failed job, not a crashed server thread
            outcome = dict(status="failed", exit_code=process.returncode, error=f"{type(error).__name__}: {error}")
        finally:
            log.close()
        if outcome["status"] != "complete" and "error" not in outcome:
            tail = (directory / "log.txt").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-6:]
            outcome["error"] = " | ".join(tail)[-800:]
        atomic_json(directory / "receipt.json", {**receipt, **outcome, "finished_at": time.time()})
        with _guard:
            _active.pop(job_id, None)

    threading.Thread(target=finish, daemon=True).start()
    return receipt


def status(job_id, wait_seconds=0):
    directory = _directory(job_id)
    if not (directory / "receipt.json").is_file():
        raise ValueError("Unknown motion job")
    deadline = time.monotonic() + max(0, min(float(wait_seconds), 900))
    while True:
        receipt = _receipt(directory)
        if receipt["status"] != "running" or time.monotonic() >= deadline:
            break
        time.sleep(.25)
    if receipt["status"] == "running" and job_id not in _active:
        receipt["status"] = "interrupted_unverified"
        receipt["note"] = "The server restarted while this ran. Read the log; finished clips are in the directory."
    return receipt


def report(receipt):
    """What a caller needs from a receipt, without the bookkeeping."""
    out = {k: receipt[k] for k in ("job_id", "status", "prompt", "duration", "game_style") if k in receipt}
    if receipt["status"] == "complete":
        result = receipt["result"]
        out["clips"] = [dict(seed=f["seed"], path=f["fbx"]) for f in result["files"]]
        out["fps"] = result.get("fps")
        out["seconds_spent"] = result.get("seconds")
        out["next"] = ("adopt_generated_motion(path=<a clip>, rig='r6_classic') puts one on the rig; adopt two or "
                       "three and compare render_preview before choosing. The same prompt with new seeds is fast.")
    elif receipt["status"] == "running":
        out["next"] = "get_motion_job(job_id, wait_seconds=120)"
        out["log"] = receipt["log"]
    else:
        out["error"] = receipt.get("error") or receipt.get("note")
        out["log"] = receipt["log"]
    return out


def register(mcp):
    @mcp.tool()
    def generate_motion(prompt: str, duration: float = 3.0, count: int = 4, seeds: list[int] | None = None,
                        game_style: bool = False, name: str | None = None, wait_seconds: int = 180) -> dict:
        """Generate a humanoid performance from a text description with the local motion model (HY-Motion 1.0,
        on this PC's GPU). Returns count variations of the same prompt as clip files; each is a full-body
        performance at 30 fps: stepping feet, weight, hips and shoulders, its own opening stance.
        Prompt: English, 'A person ...', under 60 words, what the limbs and torso do in order, one or two
        actions ('A person steps forward and throws a powerful right straight punch, then pulls the fist back
        into a fighting stance'). It does not understand creatures, emotions or looks, scenery, props, cameras,
        two people, loops or moving in place; describe the body motion a prop or enemy would cause instead.
        duration 0.7-12 s: give the action the time a person needs (a punch 2-3 s, a combo 4-6 s); the timing is
        realistic, and retime_animation makes it snappy afterwards. seeds repeats known variations; game_style
        leans toward the model's game-animation data. The first run of a new prompt loads a 16 GB text encoder
        (about a minute); the same prompt again takes seconds. If it is still running after wait_seconds the
        job id is returned for get_motion_job. Next: adopt_generated_motion on the clips worth a look.
        Licence: Tencent HY-Motion 1.0 Community License. It covers outputs too and excludes use in the EU, UK
        and South Korea; a game published there needs that checked before shipping these clips."""
        receipt = submit(prompt, duration=duration, seeds=seeds, count=count, game_style=game_style, name=name)
        return report(status(receipt["job_id"], wait_seconds))

    @mcp.tool()
    def get_motion_job(job_id: str, wait_seconds: int = 0) -> dict:
        """Status and clips of a generate_motion job; wait_seconds (up to 900) waits for it to finish."""
        return report(status(job_id, wait_seconds))
