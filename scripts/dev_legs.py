"""Dev harness for leg grounding: cached source clips -> retarget -> numbers and review sheets.

    python scripts/dev_legs.py cache <name>=<clip.fbx> ...      import once (Blender), cache the measured source
    python scripts/dev_legs.py run <strategy> [name ...]        retarget cached clips, print leg numbers
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server'))
SCRATCH = ROOT / 'animmcp-scratch' / 'legs'
os.environ.setdefault('ANIMMCP_JOB_DIR', str(SCRATCH / 'jobs'))

from animation_mcp import leg_report  # noqa: E402
from animation_mcp.compiler import compile_plan  # noqa: E402
from animation_mcp.engine_fallback import FallbackEngine  # noqa: E402
from animation_mcp.library import Library, RigProfile  # noqa: E402
from animation_mcp.retarget import retarget  # noqa: E402
from animation_mcp.schemas import Plan  # noqa: E402


def cache(name, path):
    from animation_mcp.motion_assets import read_generated_motion
    data, _ = read_generated_motion(path, fps=60)
    (SCRATCH / 'src' / f'{name}.json').write_text(json.dumps(data))
    return data


def source(name):
    data = json.loads((SCRATCH / 'src' / f'{name}.json').read_text())
    rig = RigProfile.load(data['rig'])
    plan = Plan.from_dict(data['plan'])
    lib = Library(); lib._rigs[rig.name] = rig
    prog = compile_plan(plan, lib)
    engine = FallbackEngine(); engine.new_scene(rig.raw, plan.fps); engine.solve(prog)
    return rig, plan, prog, engine.bake()


def solve(plan, lib=None):
    lib = lib or Library()
    rig = lib.rig(plan.rig)
    prog = compile_plan(plan, lib)
    engine = FallbackEngine(); engine.new_scene(rig.raw, plan.fps); engine.solve(prog)
    return rig, prog, engine.bake()


def on_r6(name, strategy='grounded', **options):
    if strategy == 'grounded':
        options.setdefault('torso_twist', float(os.environ.get('LEG_TWIST', '0.5')))
    rig, plan, prog, bake = source(name)
    target = Library().rig('r6_classic')
    result = retarget(plan, bake, rig, target, ground_mode='prevent_penetration', rigid_leg_strategy=strategy,
                      program=prog, source_ground='auto', rigid_arm_strategy='fold', name=name, **options)
    return result


def sheet(plan, out, views=('side', 'front'), frames=None):
    from animation_mcp.review_render import render_review
    rig, prog, bake = solve(plan)
    return render_review(rig, prog, bake, str(out), plan.name, views=list(views), frames=frames)


if __name__ == '__main__':
    mode, *rest = sys.argv[1:]
    if mode == 'cache':
        for item in rest:
            name, path = item.split('=', 1)
            t = time.time(); cache(name, path); print(name, 'cached', round(time.time() - t, 1), 's')
    elif mode == 'run':
        strategy, *names = rest
        names = names or sorted(p.stem for p in (SCRATCH / 'src').glob('*.json'))
        for name in names:
            t = time.time()
            plan = on_r6(name, strategy)
            rig, prog, bake = solve(plan)
            print(leg_report.summary(leg_report.measure(rig, bake), f'{name} [{strategy}] {round(time.time() - t, 1)}s'))
