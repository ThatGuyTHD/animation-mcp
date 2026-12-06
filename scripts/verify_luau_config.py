"""Compile and inspect generated configuration in the named native Studio."""
import argparse
import asyncio
import json
from pathlib import Path

from animation_mcp.compiler import compile_plan
from animation_mcp.library import Library
from animation_mcp.roblox_export import build_combat_config, emit_combat_config_luau
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.studio_adapter import studio_call


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--studio-id", required=True)
    args = parser.parse_args()
    library = Library()
    cue = '炎 "burst"\n\x01 café'
    plan = Plan(name="config_encoding_check", rig="r6_classic", beats=[Beat("a", t=0, dur=0),
        Beat("b", t=1, dur=0)], markers=[MarkerSpec("a", "VFX", cue), MarkerSpec("b", "VFX", cue)])
    program = compile_plan(plan, library)
    config = build_combat_config(program, plan, library)
    config['end'] = {'quote"key': "value", 'nested_empty': {}}
    code = emit_combat_config_luau(config)
    output = Path(__file__).resolve().parents[1]/"exports"/"quality_upgrade"/"studio"
    output.mkdir(parents=True, exist_ok=True)
    (output/"encoding_config.luau").write_text(code, encoding="utf-8")
    check = 'local cfg = (function()\n' + code + '\nend)()\n' + r'''
assert(#cfg.hits == 0 and next(cfg.sfx) == nil, "Empty tables did not load")
assert(#cfg.cueTimeline.cues == 2, "Repeated cue was lost")
assert(cfg.cueTimeline.cues[1].value == cfg.cueTimeline.cues[2].value, "Cue text changed")
assert(cfg["end"]['quote"key'] == "value", "Dictionary key escaping changed")
return {status="passed", cue=cfg.cueTimeline.cues[1].value,
    cue_count=#cfg.cueTimeline.cues, hit_count=#cfg.hits, duration=cfg.duration}
'''
    result = asyncio.run(studio_call("execute_luau", dict(studio_id=args.studio_id, datamodel_type="Edit", code=check)))
    (output/"config_encoding_native.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
