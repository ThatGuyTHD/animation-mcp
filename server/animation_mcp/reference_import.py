"""import_reference_clip: extract TIMING knowledge from a downloaded mocap clip
(BVH from Mixamo/Rokoko/DeepMotion/Plask exports). We deliberately do not
retarget motion - we mine the clip for beat structure (activity peaks),
cadence and hold lengths, and store that as a reference entry the AI can apply
to plans. Pure-python BVH parsing, rotation-channel activity analysis.
"""
from __future__ import annotations

import math
import os
from typing import Any


def _parse_bvh(path: str) -> tuple[int, float, list[list[float]]]:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if "MOTION" not in text:
        raise ValueError("not a BVH file (no MOTION section)")
    head, motion = text.split("MOTION", 1)
    n_channels = 0
    for line in head.splitlines():
        line = line.strip()
        if line.startswith("CHANNELS"):
            n_channels += int(line.split()[1])
    lines = [ln.strip() for ln in motion.strip().splitlines()]
    frames = 0
    frame_time = 1.0 / 30.0
    data: list[list[float]] = []
    for ln in lines:
        if ln.lower().startswith("frames:"):
            frames = int(ln.split(":")[1])
        elif ln.lower().startswith("frame time:"):
            frame_time = float(ln.split(":")[1])
        elif ln and (ln[0].isdigit() or ln[0] in "-."):
            vals = [float(x) for x in ln.split()]
            if len(vals) >= n_channels - 6:
                data.append(vals)
    return frames or len(data), frame_time, data


def analyze_bvh(path: str, name: str = "", tags: list[str] | None = None) -> dict[str, Any]:
    frames, frame_time, data = _parse_bvh(path)
    if len(data) < 4:
        raise ValueError("BVH has too few frames to analyze")
    fps = 1.0 / frame_time

    # rotation activity = sum of |delta| across all rotation channels
    # (first 3 channels are usually root position - excluded from activity,
    # used for travel measurement)
    activity: list[float] = [0.0]
    travel = 0.0
    for i in range(1, len(data)):
        a, b = data[i - 1], data[i]
        rot_delta = sum(abs(b[j] - a[j]) for j in range(3, min(len(a), len(b))))
        activity.append(rot_delta)
        travel += math.dist(a[:3], b[:3])

    # smooth + normalize
    sm = [sum(activity[max(0, i - 2):i + 3]) / len(activity[max(0, i - 2):i + 3])
          for i in range(len(activity))]
    peak_v = max(sm) or 1.0
    norm = [v / peak_v for v in sm]

    # peaks = strike-like moments; quiet runs = holds
    peaks: list[int] = []
    for i in range(2, len(norm) - 2):
        if norm[i] > 0.45 and norm[i] >= norm[i - 1] and norm[i] >= norm[i + 1]:
            if not peaks or (i - peaks[-1]) * frame_time > 0.15:
                peaks.append(i)
    holds: list[int] = []
    run = 0
    for i, v in enumerate(norm):
        if v < 0.12:
            run += 1
        else:
            if run >= 4:
                holds.append(run)
            run = 0

    beat_times = [round(p * frame_time, 3) for p in peaks]
    gaps = [round(b - a, 3) for a, b in zip(beat_times, beat_times[1:])]
    obs = [
        f"{len(peaks)} activity peaks over {len(data)*frame_time:.2f}s "
        f"(clip fps {fps:.0f}).",
        f"Peak cadence: {gaps if gaps else 'single action'} seconds between peaks.",
        f"Root travels {travel:.1f} units total - "
        + ("significant locomotion; consider gameplay root motion." if travel > 50 else "mostly in place."),
    ]
    if holds:
        obs.append(f"Quiet holds of {sorted(holds, reverse=True)[:3]} frames detected - "
                   f"contact/settle holds in the source.")
    return {
        "name": name or os.path.splitext(os.path.basename(path))[0],
        "tags": (tags or []) + ["imported", "bvh"],
        "source": f"bvh: {os.path.basename(path)}",
        "fps": round(fps, 2),
        "beat_times": beat_times,
        "beat_labels": [f"peak_{i+1}" for i in range(len(beat_times))],
        "contact_hold_frames": max(holds) if holds else 0,
        "observations": obs,
    }
