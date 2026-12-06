"""Leg and loop-seam numbers for saved sessions or exported clips.

    python scripts/measure_legs.py <session.json | folder | clip.anim.json> [...]

A folder is searched for session state files. An .anim.json is looked up by its provenance session id
in the folders given after it (or its own tree).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server'))
from animation_mcp import leg_report  # noqa: E402
from animation_mcp.library import Library  # noqa: E402
from animation_mcp.schemas import BakeResult  # noqa: E402


def sessions_in(folder):
    for path in Path(folder).rglob('*.json'):
        if path.stat().st_size < 2000:
            continue
        try:
            head = path.open(encoding='utf-8').read(400)
        except OSError:
            continue
        if '"session_id"' in head and '"schema_version"' in head:
            yield path


def measure_session(path, lib):
    d = json.loads(Path(path).read_text(encoding='utf-8'))
    if not d.get('bake') or not d.get('plan'):
        return None
    rig = lib.rig(d['rig_name'])
    bake = BakeResult.from_dict(d['bake'])
    loop = bool(d['plan'].get('loop'))
    report = leg_report.measure(rig, bake, loop=loop)
    return d['plan'].get('name', path.stem), d['session_id'], report


def main(args):
    lib = Library()
    index = {}
    for a in args:
        if Path(a).is_dir():
            for p in sessions_in(a):
                try:
                    sid = json.loads(p.read_text(encoding='utf-8')).get('session_id')
                except ValueError:
                    continue
                if sid:
                    index[sid] = p
    targets = []
    for a in args:
        p = Path(a)
        if p.name.endswith('.anim.json'):
            sid = json.loads(p.read_text(encoding='utf-8'))['provenance']['session_id']
            if sid not in index:
                for s in sessions_in(p.parent.parent):
                    index[json.loads(s.read_text(encoding='utf-8')).get('session_id')] = s
            targets.append(index[sid])
        elif p.is_file():
            targets.append(p)
    if not targets:
        targets = sorted(set(index.values()))
    out = {}
    for t in targets:
        row = measure_session(t, lib)
        if row:
            name, sid, report = row
            out[name] = report
            print(leg_report.summary(report, name))
    return out


if __name__ == '__main__':
    main(sys.argv[1:])
