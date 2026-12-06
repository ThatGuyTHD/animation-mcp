"""Verify the exported cue player against real AnimationTracks in the owned lab."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import time
import uuid

from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.roblox_export import export_all
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.studio_adapter import literal, operation_code, studio_call


async def main(studio_id, output):
    output.mkdir(parents=True, exist_ok=False)
    measurement = await studio_call('execute_luau', dict(studio_id=studio_id, datamodel_type='Server', code=operation_code({}, '''
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local lab=workspace:FindFirstChild('AnimMCPQualityLab')
assert(lab and lab:GetAttribute('Owner')=='Animation MCP quality validation','Expected owned lab')
return game:GetService('HttpService'):JSONEncode({R6=IO.inspectRig(lab.R6,'cue_R6'),R15=IO.inspectRig(lab.R15,'cue_R15')})
''')), studio_id)
    (output/'measured_rigs.json').write_text(json.dumps(measurement, indent=2), encoding='utf-8')
    library = Library()
    rows = []
    for rig_name, raw in measurement.items():
        rig = RigProfile.load(raw)
        library._rigs[rig.name] = rig
        for long in (False, True):
            duration = 20 if long else 1.2
            joint = 'Right Arm' if rig_name == 'R6' else 'RightUpperArm'
            beats = [Beat('start', t=0, dur=0), Beat('release', t=.4, dur=0, joints={joint: [-35, 0, -15]}),
                     Beat('settle', t=.8, dur=0, joints={joint: [0, 0, 0]})]
            markers = [MarkerSpec('start', 'VFX', 'charge_start'), MarkerSpec('release', 'VFX', 'burst'),
                       MarkerSpec('release', 'VFX', 'burst'), MarkerSpec('settle', 'VFX', 'charge_end')]
            if long:
                beats += [Beat('charge2', t=10, dur=0), Beat('release2', t=10.4, dur=0, joints={joint: [-35, 0, -15]}),
                          Beat('settle2', t=14, dur=0, joints={joint: [0, 0, 0]})]
                markers += [MarkerSpec('charge2', 'VFX', 'charge_start'), MarkerSpec('release2', 'VFX', 'burst'),
                            MarkerSpec('release2', 'VFX', 'burst'), MarkerSpec('settle2', 'VFX', 'charge_end')]
            beats.append(Beat('end', t=duration, dur=0))
            markers.append(MarkerSpec('end', 'VFX', 'endpoint'))
            plan = Plan(name=f'{rig_name}_cue_{"long" if long else "short"}', rig=rig.name, fps=30,
                        beats=beats, markers=markers, metadata={'purpose': 'Native lifecycle diagnostic; not art acceptance'})
            program = compile_plan(plan, library)
            engine = FallbackEngine(); engine.new_scene(rig.raw, plan.fps); engine.solve(program)
            files = export_all(str(output/'exports'), engine.bake(), program, plan, library, rig,
                               provenance={'implementation_hash': IMPLEMENTATION_HASH})
            (Path(files['anim_json']).parent/'plan.json').write_text(json.dumps(plan.to_dict(), indent=2), encoding='utf-8')
            rows.append(dict(rig=rig_name, long=long, files=files,
                             animation=json.loads(Path(files['anim_json']).read_text(encoding='utf-8')),
                             timeline=json.loads(Path(files['cues_json']).read_text(encoding='utf-8'))))
    root = Path(__file__).resolve().parents[1]
    source = (root/'roblox/CuePlayer.luau').read_text(encoding='utf-8')
    cases = (root/'scripts/cue_runtime_cases.luau').read_text(encoding='utf-8')
    job = (root/'scripts/cue_runtime_native.luau').read_text(encoding='utf-8')
    payload = dict(job_id=uuid.uuid4().hex, rows=rows)
    (output/'payload.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
    code = ('local CuePlayer=(function()\n'+source+'\nend)()\nlocal Cases=(function()\n'+cases+'\nend)()\n'
            + operation_code(payload, job))
    (output/'executed.luau').write_text(code, encoding='utf-8')
    dispatched = await studio_call('execute_luau', dict(studio_id=studio_id, datamodel_type='Server', code=code), studio_id)
    (output/'dispatch.json').write_text(json.dumps(dispatched, indent=2), encoding='utf-8')
    record = dispatched['record']
    deadline, phase = time.monotonic()+80, None
    while time.monotonic() < deadline:
        await asyncio.sleep(.4)
        read = 'local name=game:GetService("HttpService"):JSONDecode('+literal(record)+')\nreturn game:GetService("ServerStorage")[name].Value'
        report = await studio_call('execute_luau', dict(studio_id=studio_id, datamodel_type='Server', code=read), studio_id)
        (output/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        if report.get('phase') != phase:
            phase = report.get('phase'); print(json.dumps(dict(phase=phase, status=report['status'])), flush=True)
        if report['status'] != 'running':
            report.update(implementation_hash=IMPLEMENTATION_HASH,
                          runtime_sha256=hashlib.sha256(source.encode()).hexdigest(),
                          executed_sha256=hashlib.sha256(code.encode()).hexdigest(),
                          studio_id=studio_id, place_id=126793210818305)
            (output/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            assert report['status']=='passed', report
            print(json.dumps(dict(status='passed', core_cases=report['core']['passed'], native_tracks=len(report['tracks']), output=str(output))))
            return
    raise TimeoutError('Native cue test did not finish; inspect its exact record before stopping Play')


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--studio-id',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    asyncio.run(main(args.studio_id,args.output.resolve()))
