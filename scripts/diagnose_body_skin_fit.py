"""Capture exact rejected root deltas without weakening or committing a fit."""
import json
from pathlib import Path
from animation_mcp import surface_support as support
from animation_mcp.compiler import compile_plan
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def main():
    root=Path(__file__).resolve().parents[1];source=root/'exports/quality_upgrade/body_skin/protocol_r1'
    out=root/'exports/quality_upgrade/body_skin/diagnosis_r1';out.mkdir(parents=True,exist_ok=False)
    lib=Library();rig=RigProfile.load(read(source/'lying/guided/rig.json'));lib._rigs[rig.name]=rig
    plan=Plan.from_dict(read(source/'lying/guided/plan.json'));original=support.root_fit_movement
    def capture(specs,before,after,limit):
        rows=[]
        for f,(a,b) in enumerate(zip(before,after)):
            delta=[y-x for x,y in zip(a,b)]
            axes={axis for s in specs.values() if s.get('constraint_kind')=='root_position' and s['active_start']<=f<=s['active_end'] for axis in s['position_axes']}
            if any(abs(v)>1e-7 and axis not in axes for axis,v in zip(('x','y','z'),delta)):
                rows.append(dict(frame=f,before=a,after=b,delta=delta,allowed_axes=sorted(axes)))
        (out/'root_deltas.json').write_text(json.dumps(dict(implementation_hash=IMPLEMENTATION_HASH,specs=specs,before=before,after=after,violations=rows),indent=2),encoding='utf-8')
        print(json.dumps(dict(count=len(rows),worst=sorted(rows,key=lambda r:max(map(abs,r['delta'])),reverse=True)[:5])),flush=True)
        return original(specs,before,after,limit)
    support.root_fit_movement=capture
    try: support.fit_supports(plan,compile_plan(plan,lib),rig,lib,read(source/'supports.json'),max_adjustment=.1,tolerance=.002,iterations=8,subsamples=2)
    except ValueError as error:
        (out/'failure.json').write_text(json.dumps(dict(error=str(error),implementation_hash=IMPLEMENTATION_HASH)),encoding='utf-8')
        print(str(error),flush=True)
    finally:support.root_fit_movement=original


if __name__=='__main__':main()
