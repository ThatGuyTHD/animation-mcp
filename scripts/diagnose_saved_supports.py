"""Reproduce a saved support failure through a fresh public MCP session."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


async def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    read = lambda p: json.loads(p.read_text(encoding='utf-8'))
    profile = read(args.source / 'rig.json'); plan = read(args.source / 'plan.json')
    supports = read(args.supports)['supports']
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out / 'state'), 'ANIMMCP_EXPORT_DIR': str(out / 'exports')})
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            sid = unpack(await client.call_tool('create_rig_session', dict(rig=profile['name'], rig_profile=profile,
                                                                         fps=plan['fps'], engine='fallback')))['session_id']
            unpack(await client.call_tool('set_plan', dict(session_id=sid, plan_json=json.dumps(plan))))
            before = unpack(await client.call_tool('get_plan', dict(session_id=sid)))
            result = await client.call_tool('fit_model_supports', dict(session_id=sid, supports=supports,
                max_adjustment=.15, tolerance=.002, iterations=10, subsamples=2))
            after = unpack(await client.call_tool('get_plan', dict(session_id=sid)))
            unpack(await client.call_tool('release_session_engine', dict(session_id=sid)))
            report = dict(implementation_hash=IMPLEMENTATION_HASH, session_id=sid, source=str(args.source.resolve()),
                is_error=bool(result.isError), error=[c.text for c in result.content if hasattr(c, 'text')],
                plan_preserved=before == after, scope='Exact saved failed pose, current diagnostic code, no guard bypass.')
    with (out / 'report.json').open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--source', type=Path, required=True)
    p.add_argument('--supports', type=Path, required=True); p.add_argument('--output', type=Path, required=True)
    asyncio.run(main(p.parse_args()))
