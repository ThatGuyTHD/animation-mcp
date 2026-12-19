"""The safety net for saved sessions: solve a copy of every saved session with the code as it is now and
say what came out differently.

    .venv\\Scripts\\python.exe scripts\\check_sessions.py            report
    .venv\\Scripts\\python.exe scripts\\check_sessions.py --accept   report, then keep this run as the baseline

Each session is compared with two things:
  baseline  the last run kept with --accept. Anything here changed since you last said it was right.
  saved     the bake stored in the session file by whatever code last solved it. Differences are
            expected once the code has moved on; a session saved by this exact code must not differ.

Every channel is compared: joint rotations, root travel, limb slides, joint positions, and the markers,
hits, hit-stops and game travel a game would be given.

The sessions folder (default exports\\.sessions) is only read. Copies, the baseline and the report go
under --out (default animmcp-scratch\\session_check, which git ignores: they hold your clips' names).

Exit code 0: nothing differs from the baseline and every session solves. 1: something changed or failed.
2: the check cannot be trusted (a session saved by this code solved differently).

To see what two versions of the code do differently, keep one version's run and compare the other:
    ... check_sessions.py --code <other checkout> --out <folder> --accept
    ... check_sessions.py --out <folder>
"""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import math
import os
import shutil
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROTATION, DISTANCE = 1e-4, 1e-6  # degrees, studs: below these two bakes are the same


# ------------------------------------------------------------------ comparing
def turn_between(p, q) -> float:
    """Degrees between two unit quaternions (x, y, z, w); atan2 stays exact near zero, acos does not."""
    x1, y1, z1, w1 = p
    x2, y2, z2, w2 = q
    w = w1 * w2 + x1 * x2 + y1 * y2 + z1 * z2
    x = w1 * x2 - x1 * w2 - y1 * z2 + z1 * y2
    y = w1 * y2 + x1 * z2 - y1 * w2 - z1 * x2
    z = w1 * z2 - x1 * y2 + y1 * x2 - z1 * w2
    return math.degrees(2 * math.atan2(math.sqrt(x * x + y * y + z * z), abs(w)))


def farthest(a: dict, b: dict, measure, missing=None):
    """(largest difference, name, frame) over two {name: [value per frame]} tables."""
    worst = (0.0, None, None)
    for name in sorted(set(a) | set(b)):
        left, right = a.get(name), b.get(name)
        if left is None or right is None:
            if missing is None:
                continue
            left = left or [missing] * len(right)
            right = right or [missing] * len(left)
        for frame, (p, q) in enumerate(zip(left, right)):
            d = measure(p, q)
            if d > worst[0]:
                worst = (d, name, frame)
    return worst


def compare(old: dict, new: dict) -> dict:
    """{channel: what differs} between two results {bake, program}; empty when they are the same."""
    out = {}
    a, b = old["bake"], new["bake"]
    for key in ("frames", "fps"):
        if a[key] != b[key]:
            out[key] = f"{a[key]} -> {b[key]}"
    if set(a["joints"]) != set(b["joints"]):
        out["joints"] = f"{sorted(set(a['joints']) ^ set(b['joints']))} added or removed"
    d, name, frame = farthest(a["local_quats"], b["local_quats"], turn_between)
    if d > ROTATION:
        out["rotation_deg"] = (round(d, 4), name, frame)
    d, _, frame = farthest({"root": a["root_pos"]}, {"root": b["root_pos"]}, math.dist)
    if d > DISTANCE:
        out["root_studs"] = (round(d, 6), "root", frame)
    d, name, frame = farthest(a.get("local_pos") or {}, b.get("local_pos") or {}, math.dist, missing=(0.0, 0.0, 0.0))
    if d > DISTANCE:
        out["slide_studs"] = (round(d, 6), name, frame)
    d, name, frame = farthest(a.get("world_pos") or {}, b.get("world_pos") or {}, math.dist)
    if d > DISTANCE:
        out["position_studs"] = (round(d, 6), name, frame)
    p, q = old.get("program"), new.get("program")
    if p and q:
        def events(program):
            return dict(
                markers=sorted((m["frame"], m["name"], str(m["value"])) for m in program.get("markers") or []),
                hits=sorted((h.get("frame"), str(h.get("effector")), str(h.get("index"))) for h in program.get("hits") or []),
                pauses=sorted(tuple(x) for x in program.get("pauses") or []),
                loop=bool(program.get("loop")), priority=program.get("priority"))
        was, now = events(p), events(q)
        for key in was:
            if was[key] != now[key]:
                gone = Counter(map(str, was[key] if isinstance(was[key], list) else [was[key]]))
                came = Counter(map(str, now[key] if isinstance(now[key], list) else [now[key]]))
                out[key] = f"-{list((gone - came).elements())[:4]} +{list((came - gone).elements())[:4]}"
        travel = [{"root": [x for _, x in program.get("gameplay_root") or []]} for program in (p, q)]
        if len(travel[0]["root"]) != len(travel[1]["root"]):
            out["game_travel"] = f"{len(travel[0]['root'])} -> {len(travel[1]['root'])} samples"
        else:
            d, _, frame = farthest(*travel, math.dist)
            if d > DISTANCE:
                out["game_travel_studs"] = (round(d, 6), "root", frame)
    return out


# ------------------------------------------------------------------ one session (in a worker process)
def _worker_init(server_dir: str):
    sys.path.insert(0, server_dir)  # ahead of the editable install, so --code really runs that code
    import animation_mcp

    assert Path(animation_mcp.__file__).resolve().parent.parent == Path(server_dir).resolve(), animation_mcp.__file__


def solve_one(path: str, baseline: str, keep: str) -> dict:
    """Solve the copy at ``path`` as the server would, and compare. Writes the result to ``keep``."""
    started = time.perf_counter()
    row = dict(id=Path(path).stem)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        plan = data["plan"]
        row.update(name=plan.get("name"), rig=plan.get("rig"), revision=data.get("revision"),
                   animate=bool(plan.get("sheet")), saved_hash=data.get("implementation_hash"))
        from animation_mcp import server

        session = server.Session(session_id=data["session_id"])
        session.restore(data)
        session.engine_preference = "fallback"
        session.dirty, session.program, session.bake = True, None, None  # solve again even if nothing changed
        program, bake = session.ensure_solved()
        new = json.loads(json.dumps(dict(bake=bake.to_dict(), program=program.to_dict())))
        row["frames"] = bake.frames
        if data.get("bake"):
            row["saved_engine"] = data["bake"].get("engine")
            row["vs_saved"] = compare(dict(bake=data["bake"], program=data.get("program")), new)
        before = Path(baseline)
        if baseline and before.is_file():
            with gzip.open(before, "rt", encoding="utf-8") as stream:
                row["vs_baseline"] = compare(json.load(stream), new)
        with gzip.open(keep, "wt", encoding="utf-8", compresslevel=3) as stream:
            json.dump(new, stream)
    except Exception as error:  # a clip that no longer solves is the finding that matters most
        row.update(error=f"{type(error).__name__}: {error}", trace=traceback.format_exc()[-1500:])
    row["seconds"] = round(time.perf_counter() - started, 2)
    return row


# ------------------------------------------------------------------ the run
def copy_sessions(source: Path, into: Path, only: list[str]) -> tuple[list[Path], Counter]:
    """Copies of the saved sessions that hold a clip. Lock files and revision folders are left alone."""
    into.mkdir(parents=True)
    copies, skipped = [], Counter()
    for path in sorted(source.glob("*.json")):
        if only and not any(path.stem.startswith(x) for x in only):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            skipped["unreadable"] += 1
            continue
        if not isinstance(data, dict) or "schema_version" not in data:
            skipped["not a session"] += 1
        elif not data.get("plan"):
            skipped["no clip"] += 1
        else:
            copies.append(Path(shutil.copyfile(path, into / path.name)))
    return copies, skipped


def describe(row: dict, key: str) -> str:
    parts = []
    for channel, value in row[key].items():
        if isinstance(value, (list, tuple)):
            amount, name, frame = value
            parts.append(f"{channel} {amount} ({name}, frame {frame})")
        else:
            parts.append(f"{channel} {value}")
    return f"{row['id'][:8]}  {row.get('name')}  [{row.get('rig')}]: " + "; ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sessions", type=Path, default=REPO / "exports" / ".sessions", help="saved sessions (only read)")
    ap.add_argument("--out", type=Path, default=REPO / "animmcp-scratch" / "session_check", help="baseline, report, scratch")
    ap.add_argument("--accept", action="store_true", help="keep this run's results as the new baseline")
    ap.add_argument("--code", type=Path, default=REPO, help="checkout whose server/ code does the solving")
    ap.add_argument("--only", nargs="*", default=[], help="session ids, or their first characters")
    ap.add_argument("--jobs", type=int, default=max(1, min(8, (os.cpu_count() or 4) - 2)))
    ap.add_argument("--show", type=int, default=25, help="changed sessions to print per list (all are in report.txt)")
    args = ap.parse_args()
    source, out = args.sessions.resolve(), args.out.resolve()
    if not source.is_dir():
        ap.error(f"no sessions folder at {source}")
    if out == source or out.is_relative_to(source) or source.is_relative_to(out):
        ap.error("--out must be outside the sessions folder, and not contain it")
    out.mkdir(parents=True, exist_ok=True)
    baseline = out / "baseline"
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="run-", dir=out, ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        # the server writes only here, whatever it is asked to do
        for name in [n for n in os.environ if n.startswith("ANIMMCP_")]:
            del os.environ[name]
        os.environ.update(ANIMMCP_STATE_DIR=str(work / "state" / "sessions"), ANIMMCP_EXPORT_DIR=str(work / "exports"),
                          ANIMMCP_ENGINE="fallback")
        copies, skipped = copy_sessions(source, work / "copies", args.only)
        (work / "results").mkdir()
        server_dir = str(args.code.resolve() / "server")
        _worker_init(server_dir)
        from animation_mcp.sessions import IMPLEMENTATION_HASH, state_dir

        assert state_dir().is_relative_to(work), f"scratch state dir not in effect: {state_dir()}"
        rows = []
        with concurrent.futures.ProcessPoolExecutor(args.jobs, initializer=_worker_init, initargs=(server_dir,)) as pool:
            jobs = [pool.submit(solve_one, str(p), str(baseline / (p.stem + ".json.gz")), str(work / "results" / (p.stem + ".json.gz")))
                    for p in copies]
            for done, job in enumerate(concurrent.futures.as_completed(jobs), 1):
                rows.append(job.result())
                if done % 50 == 0:
                    print(f"  {done}/{len(jobs)} solved ...", flush=True)
        rows.sort(key=lambda r: (str(r.get("name")), r["id"]))

        had_baseline = (baseline / "info.json").is_file()
        failed = [r for r in rows if "error" in r]
        since_accept = [r for r in rows if r.get("vs_baseline")]
        new = [r for r in rows if had_baseline and "error" not in r and "vs_baseline" not in r]
        gone = sorted(p.name.split(".")[0] for p in baseline.glob("*.json.gz") if not (source / (p.name.split(".")[0] + ".json")).is_file())
        since_saved = [r for r in rows if r.get("vs_saved")]
        untrusted = [r for r in since_saved if r.get("saved_hash") == IMPLEMENTATION_HASH and r.get("saved_engine") != "blender"]
        same_code = sum(r.get("saved_hash") == IMPLEMENTATION_HASH for r in rows)

        lines = [f"{time.strftime('%Y-%m-%d %H:%M')}  code {IMPLEMENTATION_HASH[:12]}  {source}",
                 f"{len(rows)} sessions with a clip ({sum(r.get('animate', False) for r in rows)} made with animate), "
                 f"{len(failed)} failed to solve; skipped {dict(skipped) or 'none'}"]
        if had_baseline:
            info = json.loads((baseline / "info.json").read_text(encoding="utf-8"))
            lines.append(f"Against the baseline of {info['when']} (code {info['code'][:12]}): {len(since_accept)} changed, "
                         f"{len(new)} new, {len(gone)} no longer there.")
        else:
            lines.append("No baseline yet: run with --accept to keep this run as the one to compare against.")
        compared = sum("vs_saved" in r for r in rows)
        lines.append(f"Against each session's own saved bake: {len(since_saved)} of {compared} differ. "
                     f"{same_code} were saved by this exact code (those must not differ: {len(untrusted)} do).")

        def section(title, items, show):
            if items:
                lines.append(f"\n{title} ({len(items)}):")
                lines.extend("  " + x for x in (items if show is None else items[:show]))
                if show is not None and len(items) > show:
                    lines.append(f"  ... {len(items) - show} more in report.txt")

        def build(show):
            del lines[head:]
            section("FAILED TO SOLVE", [f"{r['id'][:8]}  {r.get('name')}  {r['error'][:200]}" for r in failed], show)
            section("CHECK NOT TRUSTWORTHY: saved by this code, solved differently", [describe(r, "vs_saved") for r in untrusted], show)
            section("Changed since the baseline", [describe(r, "vs_baseline") for r in since_accept], show)
            section("Not in the sessions folder any more", gone, show)
            section("Differs from the saved bake", [describe(r, "vs_saved") for r in since_saved], show)

        head = len(lines)
        build(None)
        (out / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (out / "report.json").write_text(json.dumps(dict(code=IMPLEMENTATION_HASH, rows=rows, gone=gone, skipped=skipped), indent=1),
                                         encoding="utf-8")
        build(args.show)
        print("\n".join(lines))

        if args.accept:
            if args.only:
                baseline.mkdir(exist_ok=True)  # replace just those, keep the rest of the baseline
            else:
                shutil.rmtree(baseline, ignore_errors=True)
                baseline.mkdir()
            kept = 0
            for result in (work / "results").glob("*.json.gz"):
                shutil.copyfile(result, baseline / result.name)
                kept += 1
            if not args.only or not had_baseline:
                (baseline / "info.json").write_text(json.dumps(dict(when=time.strftime("%Y-%m-%d %H:%M"), code=IMPLEMENTATION_HASH,
                                                                    sessions=kept)), encoding="utf-8")
            print(f"\nKept {kept} results as the baseline in {baseline}")
    print(f"\n{time.perf_counter() - started:.0f} s. Full report: {out / 'report.txt'}")
    if untrusted:
        return 2
    return 1 if failed or since_accept or gone else 0


if __name__ == "__main__":
    sys.exit(main())
