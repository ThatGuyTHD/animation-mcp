"""Exercise contact options, invalid-edit isolation and persistence through MCP."""
import asyncio
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.schemas import Plan, Beat, MarkerSpec
from verify_joint_motion_protocol import unpack


async def main():
    root = Path(__file__).resolve().parents[1]
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=Path('exports/quality_upgrade/foot_contacts/protocol'))
    parser.add_argument('--pose-support',action='store_true')
    args=parser.parse_args();out=(root/args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out/'report.json').exists():raise ValueError('Choose a new output revision to preserve prior evidence')
    env = {**os.environ, 'ANIMMCP_STATE_DIR':str(out/'state'), 'ANIMMCP_EXPORT_DIR':str(out/'exports')}
    params = StdioServerParameters(command=sys.executable, args=['-m','animation_mcp.server'], env=env, cwd=str(root))
    rows = []
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            async def call(name, **kw): return unpack(await client.call_tool(name,kw))
            for rig in (('r6_classic',) if args.pose_support else ('r15_native','r6_classic')):
                session = await call('create_rig_session', rig=rig, engine='fallback',fps=30 if args.pose_support else 60)
                sid = session['session_id']
                plan = Plan(rig=rig, name=rig+'_support_protocol', fps=60,
                    beats=[Beat('start',t=0,dur=0), Beat('end',t=1,dur=0,root_offset=[0,.3,-.3],ease='linear')],
                    markers=[MarkerSpec('end','VFX','dust'),MarkerSpec('end','VFX','dust')])
                if args.pose_support:
                    plan=Plan.from_dict(json.loads((root/'exports/quality_upgrade/foot_contacts/walk_r8/r6_classic/before_plan.json').read_text(encoding='utf-8')))
                changed = await call('set_plan',plan_json=json.dumps(plan.to_dict()),session_id=sid,expected_revision=session['revision'])
                options = dict(foot='left',from_beat='start',to_beat='end',root_adjustment='vertical',
                               max_root_adjustment=.5,fade_in=.2,fade_out=.2,ground_y=0)
                spans=[options]
                if args.pose_support:
                    spans=json.loads((root/'exports/quality_upgrade/foot_contacts/walk_r8/r6_classic/plan.json').read_text(encoding='utf-8'))['foot_locks']
                    options=spans[0]
                fitted = await call('lock_feet',spans=spans,session_id=sid,expected_revision=changed['revision'])
                if args.pose_support:assert all(c['root_adjustment']=='pose' and c['swing_clearance']==.01 for c in fitted['locks'])
                else:assert fitted['locks'][0]['fade_in'] == .2
                await call('solve_animation',session_id=sid)
                checked = await call('critique_motion',session_id=sid)
                assert checked['constraint_metrics'][0]['status'] == 'passed'
                assert checked['stats']['foot_contacts'][0]['max_error'] < .00001
                before = await call('get_plan',session_id=sid)
                invalid = await client.call_tool('lock_feet',dict(spans=[{**options,('swing_clearance' if args.pose_support else 'fade_in'):-1}],session_id=sid))
                assert invalid.isError
                after = await call('get_plan',session_id=sid)
                assert before['plan'] == after['plan'] and before['revision'] == after['revision']
                exported = await call('export_for_roblox',session_id=sid)
                await call('release_session_engine',session_id=sid)
                rows.append(dict(rig=rig,session_id=sid,fitted=fitted,contact_metrics=checked['constraint_metrics'],
                    export=exported,invalid_edit_preserved_revision=before['revision']))
    # A second server restores these exact authored options and baked evidence.
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            for row in rows:
                result = unpack(await client.call_tool('critique_motion',dict(session_id=row['session_id'])))
                assert result['constraint_metrics'] == row['contact_metrics']
                row['restart_restored_contact_evidence'] = True
    report = dict(status='passed',cases=rows,scope='Fresh MCP calls, revision isolation, export and restart persistence; no visual acceptance')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=report['status'],cases=len(rows),report=str(out/'report.json'))))


if __name__ == '__main__': asyncio.run(main())
