"""A set of clips as one Roblox model a game can use directly.

A clip on its own is a KeyframeSequence; a game needs more: every clip of a set in one place, how
long each is, when its hit lands, where the fist is and which way it travels at that moment, whether
it loops and how fast its feet run, and code that plays a clip by name whether or not it has been
uploaded yet. The pack is that: Folder <name> { AnimPack (runtime), Manifest (the data), Sequences
(the KeyframeSequences) }, built offline as an .rbxm with Lune.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import kinematics as K
from .geometry import world_transforms
from .paths import resource_dir
from .roblox_export import build_anim_json

ROBLOX_DIR = resource_dir('roblox')  # the checkout's roblox/, or the copy bundled in an installed wheel
NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def clip_info(rig, prog, bake, plan):
    """What a game needs to know about one clip."""
    fps = bake.fps
    markers = {}
    for marker in prog.markers:
        if marker.name.startswith('_') or marker.name in ('Start', 'End'):
            continue
        markers.setdefault(marker.name, []).append(round(marker.frame / fps, 4))
    info = dict(length=round((bake.frames - 1) / fps, 4), loop=bool(plan.loop), priority=plan.priority, fps=fps,
                markers={name: sorted(times) for name, times in markers.items()})
    hits = sorted(m.frame for m in prog.markers if m.name == 'Hit')
    if hits:
        info['hit'] = round(hits[0] / fps, 4)
        from .stage.strikes import for_pack
        from .stage.tools import weapon

        every = for_pack(rig, prog, bake, weapon((plan.sheet or {}).get('item')))
        strike = {k: every[0][k] for k in ('part', 'point', 'direction')} if every else strike_at(rig, bake, hits[0])
        if strike:
            info['strike'] = strike
        if every:
            info['hits'] = every
    loop = plan.metadata.get('loop') or (plan.metadata.get('before_retime') or {}).get('loop')
    if loop and loop.get('travel_speed') is not None:
        info['travelSpeed'] = loop['travel_speed']
    elif plan.loop:
        speed = treadmill_speed(rig, bake)
        if speed is not None:
            info['travelSpeed'] = speed
    travel = max(math.hypot(p[0] - bake.root_pos[0][0], p[2] - bake.root_pos[0][2]) for p in bake.root_pos)
    info['rootTravel'] = round(travel, 3)
    if prog.sheet and prog.sheet.get('travel') == 'game':
        from .stage.bridge import journey, performance

        info['travel'] = journey(performance(rig, prog.sheet)[0])
    return info


def treadmill_speed(rig, bake):
    """For an in-place walk or run made by hand: how fast the standing feet travel under the body,
    in studs per second (the speed the game should move the character at for the feet to hold the
    ground). None when the feet stand still (an idle) or the rig has no legs to measure."""
    from . import leg_report
    legs = leg_report.leg_joints(rig)
    if not legs:
        return None
    feet = [leg_report.frame_feet(rig, bake.pose(f), bake.root_pos[f], legs)
            for f in range(bake.frames)]
    speeds = []
    for side, *_ in legs:
        for f in range(bake.frames - 1):
            a, b = feet[f][side], feet[f + 1][side]
            if a['height'] <= leg_report.ON_FLOOR and b['height'] <= leg_report.ON_FLOOR:
                speeds.append(math.hypot(b['sole'][0] - a['sole'][0], b['sole'][2] - a['sole'][2]) * bake.fps)
    if len(speeds) < 4:
        return None
    speeds.sort()
    middle = speeds[len(speeds) // 2]
    return round(middle, 2) if middle > 0.5 else None


def strike_at(rig, bake, frame):
    """Which arm strikes at this frame, where its end is and which way it is moving, in the space
    of the root part the game moves (HumanoidRootPart: +X right, +Y up, -Z forward, studs)."""
    arms = [(name, rig.chains[name]) for name in ('arm_l', 'arm_r') if name in rig.chains]
    if not arms:
        return None
    origin = rig.pivot(rig.root_joint)
    before = max(0, frame - 3)

    def tips(f):
        positions, rotations = world_transforms(rig, bake.pose(f), bake.root_pos[f])
        out = {}
        for name, chain in arms:
            joint = chain['effector']
            offset = chain.get('effector_offset') or rig.leaf_tail(joint) or (0.0, 0.0, 0.0)
            out[name] = K.vadd(positions[joint], K.qrot(rotations[joint], tuple(offset)))
        return out

    now, earlier = tips(frame), tips(before)
    name = max(now, key=lambda n: K.vdist(now[n], earlier[n]))
    travel = K.vsub(now[name], earlier[name])
    if K.vlen(travel) < 1e-4:
        return None
    chain = rig.chains[name]
    return dict(part=chain['effector'], point=[round(v, 3) for v in K.vsub(now[name], origin)],
                direction=[round(v, 3) for v in K.vnorm(travel)])


def luau(value, indent=0):
    """A Luau literal: dicts as tables with bare keys where they are identifiers, lists as arrays
    (always arrays: a list of three numbers stays a list, the runtime decides what is a vector)."""
    pad, inner = '\t' * indent, '\t' * (indent + 1)
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if value is None:
        return 'nil'
    if isinstance(value, (int, float)):
        return repr(round(value, 6)) if isinstance(value, float) else str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, (list, tuple)):
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            return '{ ' + ', '.join(luau(v) for v in value) + ' }' if value else '{}'
        return '{\n' + ''.join(f'{inner}{luau(v, indent + 1)},\n' for v in value) + pad + '}'
    if isinstance(value, dict):
        if not value:
            return '{}'
        rows = []
        for key, item in value.items():
            name = key if NAME.match(str(key)) else '[' + json.dumps(str(key)) + ']'
            rows.append(f'{inner}{name} = {luau(item, indent + 1)},\n')
        return '{\n' + ''.join(rows) + pad + '}'
    raise TypeError(f'Cannot write {type(value).__name__} as Luau')


def manifest_source(name, rig_name, clips, asset_ids=None):
    table = dict(name=name, rig=rig_name, assetIds=dict(asset_ids or {}), clips=clips)
    head = ('-- Generated by Animation MCP (export_game_pack). clips: the data AnimPack.info exposes.\n'
            '-- assetIds: after uploading a clip, put its id here (ClipName = 1234567890); until then the\n'
            '-- clip plays in Studio only, from the KeyframeSequence in Sequences.\n')
    return head + 'return ' + luau(table) + '\n'


def studio_content_dir():
    base = os.environ.get('LOCALAPPDATA')
    if not base:
        return None
    versions = Path(base) / 'Roblox' / 'Versions'
    if not versions.is_dir():
        return None
    found = [d for d in versions.iterdir() if (d / 'RobloxStudioBeta.exe').is_file()]
    return (max(found, key=lambda d: d.stat().st_mtime) / 'content') if found else None


def build(name, clips, out_dir, asset_ids=None, lune=None, studio=True):
    """clips: [(clip name, rig, plan, prog, bake, provenance)]. Writes <out_dir>/<name>.rbxm, one
    animations/<clip>.rbxm per clip, the anim JSON of each and Manifest.luau; returns a summary."""
    if not NAME.match(name):
        raise ValueError('The pack name becomes an instance and module name: letters, digits and _ only')
    seen = set()
    for clip_name, *_ in clips:
        if not NAME.match(clip_name):
            raise ValueError(f'Clip name {clip_name!r}: letters, digits and _ only (it is a Luau table key)')
        if clip_name in seen:
            raise ValueError(f'Two clips are named {clip_name!r}; pass names to tell them apart')
        seen.add(clip_name)
    rigs = {rig.name for _, rig, *_ in clips}
    if len(rigs) != 1:
        raise ValueError(f'A pack is for one rig; these clips use {sorted(rigs)}')
    lune = lune or shutil.which('lune')
    if not lune:
        raise ValueError('Building a pack needs Lune (https://lune-org.github.io/docs) on PATH')
    out = Path(out_dir)
    (out / 'data').mkdir(parents=True, exist_ok=True)
    (out / 'animations').mkdir(parents=True, exist_ok=True)
    infos, spec_clips = {}, []
    for clip_name, rig, plan, prog, bake, provenance in clips:
        anim = build_anim_json(bake, prog, plan, rig)
        anim['name'] = clip_name
        if provenance:
            anim['provenance'] = provenance
        path = out / 'data' / f'{clip_name}.anim.json'
        path.write_text(json.dumps(anim), encoding='utf-8')
        infos[clip_name] = clip_info(rig, prog, bake, plan)
        spec_clips.append(dict(name=clip_name, anim_json=str(path)))
    manifest = out / 'Manifest.luau'
    manifest.write_text(manifest_source(name, next(iter(rigs)), infos, asset_ids), encoding='utf-8')
    model = out / f'{name}.rbxm'
    spec = dict(name=name, out=str(model), animations_dir=str(out / 'animations'), manifest_source=str(manifest),
                io_source=str(ROBLOX_DIR / 'AnimationIO.luau'), runtime=dict(AnimPack=str(ROBLOX_DIR / 'AnimPack.luau')),
                clips=spec_clips)
    spec_path = out / 'pack_spec.json'
    spec_path.write_text(json.dumps(spec, indent=1), encoding='utf-8')
    run = subprocess.run([lune, 'run', str(ROBLOX_DIR / 'build_pack.luau'), str(spec_path)], capture_output=True,
                         text=True, timeout=300)
    if run.returncode != 0:
        raise ValueError('Lune could not build the pack: ' + (run.stderr or run.stdout)[-800:])
    built = json.loads(run.stdout.strip().splitlines()[-1])
    result = dict(pack=str(model), manifest=str(manifest), animations=str(out / 'animations'),
                  clips={c['name']: dict(infos[c['name']], keyframes=c['keyframes']) for c in built['clips']})
    if studio:
        content = studio_content_dir()
        if content:
            target = content / 'animpacks'
            target.mkdir(exist_ok=True)
            shutil.copyfile(model, target / model.name)
            result['studio'] = dict(
                content_file=str(target / model.name),
                install_luau=(f'local pack = game:GetObjects("rbxasset://animpacks/{model.name}")[1]\n'
                              f'local old = game.ReplicatedStorage:FindFirstChild(pack.Name)\n'
                              f'if old then old:Destroy() end\n'
                              f'pack.Parent = game.ReplicatedStorage\n'
                              f'return pack:GetFullName()'),
                note='Run install_luau in Studio (Edit mode) on this PC, or drag the .rbxm into the Explorer.')
    return result
