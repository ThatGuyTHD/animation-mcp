"""Read original-skin body support gaps through a fresh public MCP process."""
import asyncio
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


async def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/body_skin/probe_r1'; out.mkdir(parents=True, exist_ok=False)
    source = root / 'exports/quality_upgrade/aiming/protocol_r3/lying/aimed'
    profile = read(source / 'rig.json'); plan = read(source / 'plan.json')
    assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest() == profile['mesh_source']['sha256']
    regions = {name: dict(joints=joints, min_weight=.5) for name, joints in {
        'pelvis': ['pelvis', 'spine_01'], 'back': ['spine_02', 'spine_03'], 'head': ['neck_01', 'Head'],
        'left_heel': ['foot_l', 'ball_l'], 'right_heel': ['foot_r', 'ball_r'],
        'left_hand': ['hand_l', 'lowerarm_l'], 'right_hand': ['hand_r', 'lowerarm_r'],
        'thighs': ['thigh_l', 'thigh_r']}.items()}
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR':str(out/'state'), 'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=300)) as client:
            await client.initialize()
            async def call(tool_name, **kw):return unpack(await client.call_tool(tool_name, kw))
            sid=(await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=30))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            await call('solve_animation',session_id=sid)
            state=read(out/'state'/(sid+'.json'))
            assert state['bake']==read(source/'bake.json')
            measurement=await call('inspect_model_regions',session_id=sid,regions=regions,include_samples=True,subsamples=2)
            await call('release_session_engine',session_id=sid)
    result=dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,source=str(source),source_bake_exact=True,
        source_asset=profile['mesh_source'],session_id=sid,measurement=measurement)
    (out/'report.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    for name,row in measurement['regions'].items():
        print(name, json.dumps([dict(frame=s['frame'],distance=s['minimum_distance'],vertex=s['witness']['vertex'])
            for s in row['samples'] if s['frame'] in (0,60,90,105,120,135,150,165,179)]),flush=True)


if __name__ == '__main__': asyncio.run(main())
