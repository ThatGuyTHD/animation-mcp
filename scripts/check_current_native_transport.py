"""Bind saved native telemetry to the current regenerated transport payload."""
import argparse
import hashlib
import json
from pathlib import Path
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    report=json.loads((args.protocol/'report.json').read_text(encoding='utf-8'));rows=[]
    args.output.mkdir(parents=True,exist_ok=False)
    for row in report['cases']:
        state=json.loads((args.protocol/'state'/(row['session_id']+'.json')).read_text(encoding='utf-8'))
        rig=RigProfile.load(state['rigs'][state['rig_name']]);lib=Library();lib._rigs[rig.name]=rig
        plan=Plan.from_dict(state['plan']);prog=compile_plan(plan,lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
        current=build_anim_json(engine.bake(),prog,plan,rig)
        original=json.loads(Path(row['export']['files']['anim_json']).read_text(encoding='utf-8'))
        fields=['keys','markers','length','fps','loop','priority','hierarchy','joints','pose_container','cue_end_marker','rig_fingerprint']
        changed=[key for key in fields if current[key]!=original[key]]
        path=args.output/(row['label']+'_current.anim.json');path.write_text(json.dumps(current,indent=2),encoding='utf-8')
        rows.append(dict(label=row['label'],identical_native_payload=not changed,changed_fields=changed,stats=current['stats'],
            exported_path=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    result=dict(status='passed' if all(r['identical_native_payload'] for r in rows) else 'failed',
        implementation_hash=IMPLEMENTATION_HASH,native_implementation_hash=report['implementation_hash'],cases=rows,
        scope='Current source regenerates byte-identical animation key/marker/hierarchy payload fields; stats/provenance are not compared')
    (args.output/'report.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2));assert result['status']=='passed'


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--protocol',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
