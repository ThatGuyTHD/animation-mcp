"""Record current public-MCP studies on existing native Studio rigs.

Run in an explicitly selected testing place in Play mode, then stop Play to
restore runtime-only camera/visibility changes. Creates no character geometry.
The recordings and telemetry are evidence, not artistic acceptance.
"""
import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.foot_contacts import sole_geometry
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.studio_adapter import studio_call, literal
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write


def now():
    return datetime.now(timezone.utc).isoformat()


async def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out/'state'), 'ANIMMCP_EXPORT_DIR': str(out/'exports')})
    rows = []; payload = []; receipts = {}
    templates=read(args.templates) if args.templates else None
    if templates:assert len(args.rigs)==1, 'Custom templates bind one existing measured rig'

    async def studio(code, mode='Server'):
        return await studio_call('execute_luau', dict(studio_id=args.studio_id, datamodel_type=mode, code=code), args.studio_id)

    target = await studio("""
assert(game:GetService('RunService'):IsRunning(), 'Start Play in the selected testing place first')
local lab=workspace:FindFirstChild('AnimMCPQualityLab')
assert(lab and lab:GetAttribute('Owner')=='Animation MCP quality validation', 'Existing owned lab required')
local floor=workspace:FindFirstChild('Baseplate')
assert(floor and floor:IsA('BasePart') and floor.CFrame.UpVector.Y>.999999, 'Measured horizontal floor required')
return game:GetService('HttpService'):JSONEncode({place_id=game.PlaceId,place_name=game.Name,
 world_floor_y=(floor.CFrame*CFrame.new(0,floor.Size.Y/2,0)).Position.Y,floor_path=floor:GetFullName()})
""")
    assert target['place_id'] == args.place_id, target
    write(out/'target.json', dict(studio_id=args.studio_id, window_title=args.window_title, **target))

    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            tool_count = len((await client.list_tools()).tools)

            async def call(tool_name, **kw):
                return unpack(await client.call_tool(tool_name, kw))

            for label in args.rigs:
                measured = await call('inspect_rig', studio_id=args.studio_id,
                    model_path=['Workspace', 'AnimMCPQualityLab', label], name='live_studies_'+label, datamodel_type='Server')
                profile = measured['profile']; rig = RigProfile.load(profile)
                assert len(rig.joints) == (6 if label == 'R6' else 15)
                origin=profile['source']['origin']
                assert abs(origin[7]-1)<1e-6, 'Native floor comparison requires an upright model pivot'
                measured_floor=target['world_floor_y']-origin[1]
                # This workflow has measured the actual test plane. A rest
                # standing reference can differ when the placed model was posed.
                rest_ground=profile['ground_y']
                profile['ground_y']=measured_floor
                profile['ground_reference']=dict(kind='measured_scene_plane',space='character',
                    scene_surface_measured=True,world_y=target['world_floor_y'],
                    source_path=target['floor_path'],rest_foot_bounds_y=rest_ground)
                rig=RigProfile.load(profile)
                if templates:
                    for field in ('joints','parts','chains'):
                        assert profile[field]==templates['rig_profile'][field], 'Template must match the actual measured '+field
                for kind in (templates['plans'] if templates else args.kinds):
                    case = label+'_'+kind; folder = out/case
                    sid = (await call('create_rig_session', rig=rig.name, rig_profile=profile, engine='fallback', fps=60))['session_id']
                    template=templates['plans'][kind] if templates else None
                    if template:
                        import copy
                        source=copy.deepcopy(template['plan']);source['rig']=rig.name;source['name']=case
                        assert source['fps']==60
                        await call('set_plan',session_id=sid,plan_json=json.dumps(source))
                        authored=dict(plan=source)
                    else:
                        authored = await call('create_motion_study', session_id=sid, kind=kind, name=case,
                            tempo=.5 if kind=='weight_shift' else 1.)
                    if template or kind != 'weight_shift':
                        await call('assemble_sequence', session_id=sid, name=case,
                            clips=[dict(plan=authored['plan'], repeat=template.get('repeat',3) if template else 4 if kind=='walk' else 3, transition=0)], loop=False)
                    await call('solve_animation', session_id=sid)
                    state = read(out/'state'/(sid+'.json'))
                    for name, value in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                        write(folder/(name+'.json'), value)
                    assert all(d['status']=='passed' for d in state['bake']['diagnostics']), state['bake']['diagnostics']
                    exported = await call('export_for_roblox', session_id=sid, serve=False)
                    animation = read(Path(exported['files']['anim_json']))
                    landmarks = {'facing':dict(joint=rig.root_joint, offset=[0,0,-1])}
                    for chain_name in ('leg_l','leg_r','arm_l','arm_r'):
                        chain = rig.chains[chain_name]
                        offset = sole_geometry(rig,chain)[0] if chain_name.startswith('leg') else chain.get('effector_offset',[0,0,0])
                        landmarks[chain_name] = dict(joint=chain['effector'],offset=list(offset))
                        if chain_name.startswith('leg'):
                            part=profile['parts'][chain['effector']];rest=part.get('rest_cframe')
                            q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
                            for x in (-1,1):
                                for z in (-1,1):
                                    local=[x*part['size'][0]/2,-part['size'][1]/2,z*part['size'][2]/2]
                                    offset=K.vadd(K.vsub(part['center'],rig.pivot(chain['effector'])),K.qrot(q,local))
                                    landmarks[f'{chain_name}_corner_{x}_{z}']=dict(joint=chain['effector'],offset=list(offset))
                    contacts = {}
                    if template:
                        for contact in template.get('contacts',[]):
                            contact=dict(contact)
                            if 'sample_windows' not in contact:contact['end']=state['bake']['frames']-1
                            else:
                                assert contact['sample_windows'] and all(0<=a<b<=state['bake']['frames']-1 for a,b in contact['sample_windows'])
                            name=contact['id'];landmarks[name]=dict(joint=rig.chains[contact['chain']]['effector'],offset=list(contact['effector_offset']))
                            contacts[name]=contact
                    for diag in state['bake']['diagnostics']:
                        if diag.get('source') == 'foot_lock':
                            contact = diag['resolved_contact']; name = contact['id']
                            landmarks[name] = dict(joint=rig.chains[contact['chain']]['effector'], offset=list(contact['effector_offset']))
                            contacts[name] = contact
                    camera = await studio("""
local DATA=game:GetService('HttpService'):JSONDecode("""+literal(dict(label=label))+""")
local lab=workspace.AnimMCPQualityLab
for _,v in ipairs(lab:GetDescendants()) do
 if v:IsA('BasePart') then v.LocalTransparencyModifier=1 elseif v:IsA('Decal') then v.Transparency=1 end
end
for _,p in ipairs(game:GetService('Players'):GetPlayers()) do
 if p.Character then for _,v in ipairs(p.Character:GetDescendants()) do
  if v:IsA('BasePart') then v.LocalTransparencyModifier=1 elseif v:IsA('Decal') then v.Transparency=1 end
 end end
end
local target=(lab[DATA.label]:GetPivot()*CFrame.new(7,0,0)).Position+Vector3.new(0,.1,0)
local cam=workspace.CurrentCamera
cam.CameraType=Enum.CameraType.Scriptable
cam.FieldOfView=35
cam.CFrame=CFrame.lookAt(target+Vector3.new(8,4,-14),target)
return game:GetService('HttpService'):JSONEncode({camera={cam.CFrame:GetComponents()},field_of_view=cam.FieldOfView,target={target.X,target.Y,target.Z}})
""", 'Client')
                    write(folder/'camera.json',camera)
                    video = folder/'native.mp4'; log_path = folder/'capture.log'
                    command = ['ffmpeg','-hide_banner','-nostats','-f','gdigrab','-framerate','60','-draw_mouse','0',
                        '-i','title='+args.window_title,'-an','-c:v','libx264','-preset','veryfast','-crf','18',
                        '-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-pix_fmt','yuv420p','-n',str(video)]
                    started = now(); started_clock = time.monotonic()
                    with log_path.open('x',encoding='utf-8') as log:
                        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=log)
                        try:
                            for _ in range(60):
                                if process.poll() is not None:
                                    raise RuntimeError('Native capture exited: '+log_path.read_text(encoding='utf-8'))
                                if 'Output #0' in log_path.read_text(encoding='utf-8'):
                                    break
                                await asyncio.sleep(.1)
                            else:
                                raise RuntimeError('Native capture did not initialize')
                            dispatch_at = now(); dispatch_offset = time.monotonic()-started_clock
                            preview = await call('preview_motion_in_studio', studio_id=args.studio_id,
                                model_path=['Workspace','AnimMCPQualityLab',label], session_id=sid,
                                expected_revision=state['revision'],observed_joints=list(rig.joints), observed_landmarks=landmarks)
                            write(folder/'pending.json',preview)
                            for _ in range(90):
                                await asyncio.sleep(1)
                                status = await call('get_studio_motion_preview', studio_id=args.studio_id,job_id=preview['job_id'])
                                if status['status'] in ('complete','failed','cancelled'):
                                    break
                            else:
                                raise RuntimeError('Native playback did not finish')
                        finally:
                            if process.poll() is None:
                                process.communicate(input=b'q',timeout=20)
                        assert process.returncode == 0, log_path.read_text(encoding='utf-8')
                    assert status['status']=='complete',status
                    receipt = read(Path(status['receipt']))
                    assert not receipt['missing_markers'],receipt['missing_markers']
                    write(folder/'receipt.json',receipt)
                    item = dict(label=case,profile=profile,landmarks=landmarks,animation=animation)
                    measured_comparison = compare([item],{case:receipt})[case]
                    curve_passed=measured_comparison['max_joint_error']<.003 and measured_comparison['max_landmark_error']<.003
                    plant_results = {}
                    for name, c in contacts.items():
                        windows=c.get('sample_windows',[(c['start'],c['end'])])
                        points = [s['landmark_positions'][name] for s in receipt['samples']
                            if any(max(0,a/60)<s['animation_time']<min(animation['length'],b/60)-1e-6 for a,b in windows)]
                        assert points
                        plant_results[name] = dict(samples=len(points),maximum_error=max(K.vdist(p,c['offset']) for p in points), anchor=c['offset'])
                        if 'sample_windows' in c:plant_results[name]['sample_windows']=windows
                        plant_results[name]['within_tolerance']=plant_results[name]['maximum_error']<.003
                        if not template:assert plant_results[name]['within_tolerance'],plant_results[name]
                    in_clip=[s for s in receipt['samples'] if 0<s['animation_time']<animation['length']-1e-6]
                    clearances=[min(p[1] for name,p in s['landmark_positions'].items() if '_corner_' in name)-measured_floor for s in in_clip]
                    floor_result=dict(world_floor_y=target['world_floor_y'],canonical_floor_y=measured_floor,
                        profile_ground_y=profile['ground_y'],minimum_foot_clearance=min(clearances),maximum_lowest_foot_clearance=max(clearances),
                        samples=len(clearances),scope='Actual native bottom corners of both measured feet against the existing horizontal Baseplate')
                    if kind=='weight_shift':assert max(abs(v) for v in clearances)<.003,floor_result
                    probe = json.loads(subprocess.run(['ffprobe','-v','error','-count_frames','-select_streams','v:0',
                        '-show_entries','stream=width,height,avg_frame_rate,nb_read_frames,duration','-of','json',str(video)],
                        capture_output=True,text=True,check=True,timeout=60).stdout)['streams'][0]
                    subprocess.run(['ffmpeg','-v','error','-i',str(video),'-f','null','-'],capture_output=True,check=True,timeout=60)
                    row = dict(label=case,status='passed' if curve_passed else 'curve_tolerance_failed',
                        curve_tolerance=.003,session_id=sid,revision=state['revision'],source_hash=state['source_hash'],
                        preview=preview,receipt=status['receipt'],export=exported,comparison=measured_comparison,
                        native_floor=floor_result,
                        native_planted_points=plant_results,markers=receipt['markers'],missing_markers=receipt['missing_markers'],
                        capture=dict(path=str(video),sha256=hashlib.sha256(video.read_bytes()).hexdigest(),probe=probe,full_decode_passed=True,
                            visual_content_verified=False,client_viewport_verified=False,
                            started_at=started,dispatch_at=dispatch_at,dispatch_offset_seconds=dispatch_offset,finished_at=now()),
                        scope='Window recording and Server native telemetry; visual and Client acceptance require inspection')
                    rows.append(row);payload.append(item);receipts[case]=receipt
                    write(folder/'report.json',row)
                    await call('release_session_engine',session_id=sid)
                    print(json.dumps(dict(case=case,status=row['status'],comparison=measured_comparison,plants=plant_results)),flush=True)
    write(out/'payload.json',payload);write(out/'receipts.json',receipts)
    passed=all(row['status']=='passed' for row in rows)
    report = dict(status='passed' if passed else 'comparison_failed',implementation_hash=IMPLEMENTATION_HASH,tool_count=tool_count,studio_id=args.studio_id,
        cases=rows,aaa_accepted=False,independent_visual_acceptance=False,
        scope='Existing native rigs, current public MCP authoring and exact Server native curve/point comparison. Window videos decode; their live Client content requires separate visual inspection.')
    write(out/'report.json',report)
    print(json.dumps(dict(status=report['status'],cases=len(rows),aaa_accepted=False)),flush=True)
    if not passed:raise SystemExit(1)


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--studio-id',required=True);p.add_argument('--place-id',type=int,required=True)
    p.add_argument('--window-title',required=True)
    p.add_argument('--rigs',nargs='+',choices=['R6','R15'],default=['R6','R15'])
    p.add_argument('--templates',type=Path,help='Optional bound rig profile and named plan/contacts/repeat entries for before/after native comparisons')
    p.add_argument('--kinds',nargs='+',choices=['weight_shift','walk','melee'],default=['weight_shift','walk','melee'])
    asyncio.run(main(p.parse_args()))
