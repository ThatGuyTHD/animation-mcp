"""Fresh MCP export/restart plus exact exported ModuleScripts loaded in Studio."""
import argparse
import asyncio
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.studio_adapter import operation_code, studio_call


def unpack(result):
    if result.isError:
        raise RuntimeError(str(result.content))
    for item in result.content:
        if hasattr(item, 'text'):
            try:
                return json.loads(item.text)
            except ValueError:
                pass
    if result.structuredContent:
        return result.structuredContent
    raise ValueError('Missing structured result')


async def main(output, studio_id=None):
    root = Path(__file__).resolve().parents[1]
    output.mkdir(parents=True, exist_ok=False)
    env = {**os.environ, 'ANIMMCP_STATE_DIR': str(output/'state'), 'ANIMMCP_EXPORT_DIR': str(output/'exports'),
           'ANIMMCP_ENGINE': 'fallback'}
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], env=env, cwd=str(root))
    weird = ']===] ]=] ]==] \\" \\n 炎\n\x01'
    report = dict(status='running', implementation_hash=IMPLEMENTATION_HASH, checks=[])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=60)) as client:
            await client.initialize()
            async def call(name, **kwargs): return unpack(await client.call_tool(name, kwargs))
            session = await call('create_rig_session', rig='r6_classic', engine='fallback', fps=30)
            sid = session['session_id']
            current = await call('set_plan', session_id=sid, expected_revision=session['revision'], plan_json=json.dumps({
                'name': 'cue_protocol', 'rig': 'r6_classic', 'fps': 30,
                'beats': [{'id': 'start', 't': 0, 'dur': 0}, {'id': 'middle', 't': .6, 'dur': 0}, {'id': 'end', 't': 1.2, 'dur': 0}],
                'markers': [{'at_beat': 'start', 'name': '_AnimMCP_CueEnd', 'value': 'authored'},
                            {'at_beat': 'middle', 'name': 'VFX', 'value': weird}, {'at_beat': 'middle', 'name': 'VFX', 'value': weird},
                            {'at_beat': 'end', 'name': 'VFX', 'value': 'end'}],
            }))
            cues = await call('export_cue_timeline', session_id=sid)
            exported = await call('export_for_roblox', session_id=sid, serve=False)
            assert exported['exported'], exported
            assert cues['timeline'] == json.loads(Path(exported['files']['cues_json']).read_text(encoding='utf-8'))
            for path in cues['runtime_files'].values(): assert Path(path).is_file(), path
            for key in ('cue_player_luau','cue_timeline_luau','cue_runtime_rbxmx'):
                assert Path(cues['runtime_files'][key]).read_bytes() == Path(exported['files'][key]).read_bytes()
            resources = await client.read_resource('animmcp://docs/cue-runtime')
            assert 'BindTrack' in resources.contents[0].text
            report.update(session_id=sid, revision=current['revision'], cue_export=cues, animation_export=exported)
            report['checks'].append('Fresh MCP standalone cue and animation exports contain identical timelines and runtime modules')
            report['checks'].append('Public cue-runtime authoring resource is discoverable and readable')
            await call('release_session_engine', session_id=sid)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=60)) as client:
            await client.initialize()
            restored = unpack(await client.call_tool('export_cue_timeline', {'session_id': sid}))
            assert restored['timeline'] == cues['timeline']
            report['checks'].append('A second fresh MCP process restores the exact exported cue timeline')
    if studio_id:
        kit = ET.parse(cues['runtime_files']['cue_runtime_rbxmx'])
        modules = {}
        for item in kit.findall(".//Item[@class='ModuleScript']"):
            props = item.find('Properties')
            modules[props.find("string[@name='Name']").text] = props.find("ProtectedString[@name='Source']").text
        native = await studio_call('execute_luau', dict(studio_id=studio_id, datamodel_type='Edit',
            code=operation_code(dict(modules=modules, expected=cues['timeline']), r'''
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local folder=Instance.new('Folder')
folder.Name='AnimMCPCueModuleCheck_'..game:GetService('HttpService'):GenerateGUID(false)
folder.Parent=game:GetService('ServerStorage')
local ok,result=xpcall(function()
    for name,source in pairs(DATA.modules) do
        local module=Instance.new('ModuleScript');module.Name=name;module.Source=source;module.Parent=folder
    end
    local Player=require(folder.CuePlayer)
    local timeline=require(folder.CueTimeline)
    local example=require(folder.CueBindingsExample)
    assert(type(example)=='function','Bindings example did not load')
    assert(#timeline.cues==4 and timeline.cues[2].value==DATA.expected.cues[2].value
        and timeline.cues[3].value==DATA.expected.cues[2].value,'Exported cue text changed')
    local player=Player.new(timeline,{})
    player:Seek(.8)
    assert(player:GetStatus().unbound_cues==4,'Exported player did not execute')
    player:Cancel()
    local encoded=Instance.new('ModuleScript');encoded.Name='PluginJsonEncoding'
    encoded.Source=IO.jsonModuleSource(DATA.expected);encoded.Parent=folder
    local actual=require(encoded)
    assert(actual.cues[2].value==DATA.expected.cues[2].value,'Plugin JSON module changed cue text')
    return {status='passed',loaded_modules=4,cues=#timeline.cues,exact_text_preserved=true,
        native_end_marker=timeline.end_marker.name}
end,debug.traceback)
folder:Destroy()
assert(ok,result)
result.fixture_removed=folder.Parent==nil
return game:GetService('HttpService'):JSONEncode(result)
''')), studio_id)
        report['native_modules'] = native
        assert native['status']=='passed' and native['fixture_removed'], native
        report['checks'].append('The three exact exported ModuleScripts load in Studio; plugin JSON quoting also round-trips delimiter/Unicode/control text')
    report['artifact_hashes'] = {key:hashlib.sha256(Path(path).read_bytes()).hexdigest() for key,path in cues['runtime_files'].items()}
    report['status']='passed'
    (output/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('status','session_id','checks')},indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--studio-id')
    args=parser.parse_args()
    asyncio.run(main(args.output.resolve(),args.studio_id))
