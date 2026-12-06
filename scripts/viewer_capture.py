"""Capture scene-viewer frames in a headless Chromium (Chrome or Edge), for tests and acceptance.

The page runs as served (same origin as its data), with a small script after viewer.js that drives
window.viewer and writes what it saw into the DOM; Chrome's --dump-dom returns it. On Windows Chrome
writes --dump-dom to a file handle, not a pipe, so the output goes through a file."""

import base64
import html
import io
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

SCRIPT = r'''<script>
(function () {
  const job = __JOB__;
  const out = { error: null, frames: {}, visited: [], clock: null, end: null };
  try {
    viewer.setCamera(job.camera);
    const keep = (st) => {
      if (job.samples.includes(st.frame) && !(st.frame in out.frames)) {
        out.frames[st.frame] = { state: st, checks: viewer.checks(), image: viewer.snapshot(job.width, job.height),
          projection: viewer.project(job.width, job.height) };
      }
    };
    if (job.play) { // play at 1x from the first frame, one display frame (1/60 s) at a time, as the page's loop does
      viewer.setFrame(job.first);
      keep(viewer.play(true));
      out.visited.push(job.first);
      for (let guard = 0; guard < 100000; guard++) {
        const st = viewer.advance(1 / 60);
        if (st.frame !== out.visited[out.visited.length - 1]) out.visited.push(st.frame);
        keep(st);
        if (st.frame >= job.last || !st.playing) break;
      }
      out.end = viewer.play(false);
    } else {
      for (const k of job.samples) keep(viewer.setFrame(k));
    }
    if (job.r) out.clock = { story: job.r.map(viewer.story), real: job.s.map(viewer.real) };
  } catch (e) { out.error = String((e && e.stack) || e); }
  const pre = document.createElement("pre"); pre.id = "capture"; pre.textContent = JSON.stringify(out);
  document.body.appendChild(pre);
})();
</script>'''


def browser() -> Optional[str]:
    """Chrome or Edge: ANIMMCP_CHROME, else on PATH, else where Windows installs them."""
    import os

    if os.environ.get("ANIMMCP_CHROME"):
        return os.environ["ANIMMCP_CHROME"]
    for name in ("chrome", "google-chrome", "chromium", "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    for path in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(path).is_file():
            return path
    return None


def capture(chrome: str, viewer: Path, served: Path, url_root: str, job: dict[str, Any], work: Path,
            name: str = "harness") -> dict[str, Any]:
    """Run `job` in the viewer page (folder `viewer`, under `served`, which `url_root` serves).
    job: camera, samples (frame numbers to snapshot), width, height; play/first/last to play at 1x from
    first to last; r/s lists to read the page's clock. Frames come back with PIL images."""
    from PIL import Image

    rel = "/" + viewer.resolve().relative_to(served.resolve()).as_posix()
    page = (viewer / "index.html").read_text(encoding="utf-8")
    page = page.replace('href="viewer.css"', f'href="{rel}/viewer.css"')
    page = page.replace('<script src="data.js"></script>', f'<script src="{rel}/data.js"></script>')
    page = page.replace('<script src="viewer.js"></script>',
                        f'<script src="{rel}/viewer.js"></script>\n' + SCRIPT.replace("__JOB__", json.dumps(job)))
    harness = served / "viewer_capture" / f"{name}.html"
    harness.parent.mkdir(parents=True, exist_ok=True)
    harness.write_text(page, encoding="utf-8")
    work.mkdir(parents=True, exist_ok=True)
    dump = work / f"{name}_dump.html"
    with open(dump, "wb") as fh:
        subprocess.run([chrome, "--headless=new", f"--user-data-dir={(work / 'browser').resolve()}", "--no-first-run",
                        "--disable-extensions", "--hide-scrollbars", "--force-device-scale-factor=1",
                        "--window-size=1280,900", "--virtual-time-budget=10000", "--dump-dom",
                        f"{url_root.rstrip('/')}/viewer_capture/{name}.html"],
                       stdout=fh, stderr=subprocess.DEVNULL, timeout=300)
    found = re.search(r'<pre id="capture">(.*?)</pre>', dump.read_text(encoding="utf-8", errors="replace"), re.S)
    if not found:
        raise RuntimeError("the capture page did not finish in the browser")
    out = json.loads(html.unescape(found.group(1)))
    if out["error"]:
        raise RuntimeError("viewer error: " + out["error"])
    for frame in out["frames"].values():
        frame["image"] = Image.open(io.BytesIO(base64.b64decode(frame["image"].split(",", 1)[1]))).convert("RGB")
    return out


def difference(a, b) -> dict[str, float]:
    """How two same-sized RGB images differ, per pixel by the largest channel difference."""
    from PIL import ImageChops

    raw = ImageChops.difference(a, b).tobytes()
    worst = [max(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
    n = len(worst)
    return dict(identical_pct=round(100 * worst.count(0) / n, 3),
                over2_pct=round(100 * sum(1 for d in worst if d > 2) / n, 3),
                over24_pct=round(100 * sum(1 for d in worst if d > 24) / n, 3),
                mean_abs=round(sum(raw) / len(raw), 4))
