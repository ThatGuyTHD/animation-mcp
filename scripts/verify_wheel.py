"""Verify the built package without importing the editable source checkout."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
import zipfile


def child(installed, report):
    sys.path.insert(0, str(installed))
    import animation_mcp
    from animation_mcp import kinematics as K
    from animation_mcp.compiler import compile_plan
    from animation_mcp.engine_fallback import FallbackEngine
    from animation_mcp.library import Library
    from animation_mcp.motion_studies import build_study
    from animation_mcp.mechanical_review import review
    from animation_mcp.paths import resource_dir
    from animation_mcp.roblox_export import export_all,build_combat_config,build_anim_json
    from animation_mcp.export_sampling import measurement_points
    from animation_mcp.schemas import Beat, FootLock, MarkerSpec, Plan,HitPause,RootMotionSeg
    from animation_mcp.sequence_authoring import assemble
    from animation_mcp.motion_retiming import retime
    from animation_mcp.motion_resampling import resample
    from animation_mcp.retarget import retarget
    from animation_mcp.motion_assets import retarget_current
    from animation_mcp.motion_matching import find_transition
    from animation_mcp.motion_metrics import inspect_landmarks, evaluate_transitions
    from animation_mcp.object_tracks import ObjectTrack
    from animation_mcp.mesh_regions import normalize_regions
    from animation_mcp.surface_support import regions_for_rig, support_specs, root_fit_movement, check_ground_fit
    from animation_mcp.rigging import validate_rig
    from animation_mcp.surface_ground import fit_surface_ground
    from animation_mcp.pose_layers import edit_contact_layer
    from animation_mcp.rigid_support import pose_rigid_translation
    from animation_mcp.geometry import measure_part_ground
    from animation_mcp.server import mcp, Session
    assert Path(animation_mcp.__file__).is_relative_to(installed)
    project = tomllib.loads((Path(__file__).resolve().parents[1]/"pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert animation_mcp.__version__ == project["version"], (animation_mcp.__version__, project["version"])
    library = Library()
    assert Path(library.assets_dir) == installed/"animation_mcp"/"bundled"/"assets"
    assert len(library.rig("r6_classic").joints) == 6
    assert len(library.rig("r15_native").joints) == 15
    boundary=pose_rigid_translation([((.86,-2.23,.68),5.25**.5)],.65,(-.09,-.16,.45),0.)
    assert boundary[1]>=-1e-8 and K.vlen(boundary)<=.65+1e-8
    assert abs(K.vdist(boundary,(.86,-2.23,.68))-5.25**.5)<1e-8
    assert FootLock('left','a','z').root_smooth_seconds==.08
    import copy
    for name in ('r6_classic','r15_native'):
        measured=copy.deepcopy(library.rig(name).raw);measured['schema']='animmcp-rig/2'
        measured.pop('ground_y');measured.pop('ground_reference',None)
        for info in measured['joints'].values():info['pivot'][1]-=3
        for part in measured['parts'].values():
            part['center'][1]-=3
            if 'rest_cframe' in part:part['rest_cframe'][1]-=3
        actual=validate_rig(measured)
        assert abs(actual['ground_y']+3)<.00001 and not actual['ground_reference']['scene_surface_measured']
        actual['ground_y']=-2.8;assert validate_rig(actual)['ground_y']==-2.8
    floor = dict(ground_y=0., samples=[dict(frame=k/2, minimum_y=.01) for k in range(5)])
    check_ground_fit(floor, floor, 3, 30, 2, .002)
    try:
        check_ground_fit(floor, dict(ground_y=0., samples=[]), 3, 30, 2, .002)
    except ValueError as error:
        assert 'complete ordered fitted floor samples' in str(error)
    else:
        raise AssertionError('Packaged guard accepted an empty fitted floor measurement')
    assert (resource_dir("assets")/"docs"/"motion_authoring.md").is_file()
    assert 'root_position' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'missing, reordered or nonfinite measurements' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'blend_space="effector"' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'heading_alignment="match"' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Smooth moving targets and object paths' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Reshape a path without replacing its source keys' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Fit actual skin against support planes' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Hold a measured skin point along the support plane' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Keep acting layers editable through contact solving' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Aim toward a person, prop or effect' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    for filename in ("motion_assets.py", "scene_workbench.py", "bpy_ops.py", "animmcp_daemon.py", "contact_inspection.py", "surface_regions.py"):
        assert (resource_dir("blender")/filename).is_file()
    assert (installed/"animation_mcp"/"bundled"/"adapters"/"convert_kimodo_motion.py").is_file()
    tree = ET.parse(resource_dir("roblox")/"AnimMCPImporter.rbxmx")
    scripts = tree.findall(".//ProtectedString[@name='Source']")
    expected = [(resource_dir("roblox")/filename).read_text(encoding="utf-8")
                for filename in ("AnimMCPImporter.luau", "AnimationIO.luau", "CuePlayer.luau", "CueBindingsExample.luau")]
    assert [s.text for s in scripts] == expected
    # every tool still answers by name; a client is shown the short list (tool_surface)
    from mcp import types
    from animation_mcp.tool_surface import CORE, GROUPS
    tools = asyncio.run(mcp.list_tools())
    tool_map={t.name:t for t in tools}
    named = set(CORE) | {name for _, names in GROUPS for name in names}
    assert named <= set(tool_map), f"tool_surface names tools that are not registered: {sorted(named - set(tool_map))}"
    listing = mcp._mcp_server.request_handlers[types.ListToolsRequest]
    shown = asyncio.run(listing(types.ListToolsRequest(method="tools/list"))).root.tools
    assert {t.name for t in shown} == set(CORE), sorted({t.name for t in shown} ^ set(CORE))
    # the pose-chart tools make, show and pack a clip using only what the wheel carries
    assert (resource_dir("assets")/"house_style.json").is_file() and (resource_dir("assets")/"docs"/"animate.md").is_file()
    examples = json.loads((resource_dir("assets")/"stage"/"examples.json").read_text(encoding="utf-8"))
    def called(name, args):
        result = asyncio.run(mcp.call_tool(name, args))
        return result[0] if isinstance(result, tuple) else result
    clip = next(e for e in examples if e["name"] == "TornadoKick")
    reply = called("animate", {k: v for k, v in clip.items() if k in ("name", "poses", "style", "fx", "rig", "travel", "loop")})
    assert any(c.type == "image" for c in reply), "animate returned no picture"
    session_id = re.search(r"session_id=([a-f0-9]{32})", "".join(c.text for c in reply if c.type == "text")).group(1)
    page = "".join(c.text for c in called("look", {"what": "viewer", "session_id": session_id}) if c.type == "text")
    assert "viewer.html" in page
    packed = bool(shutil.which("lune"))
    if packed:  # the pack's runtime and builder must come from the wheel too
        called("export_game_pack", {"name": "WheelPack", "sessions": [session_id], "studio": False,
                                    "out_dir": str(installed.parent/"pack")})
        assert (installed.parent/"pack"/"WheelPack.rbxm").stat().st_size > 1000
    assert 'observed_landmarks' in tool_map['preview_motion_in_studio'].inputSchema['properties']
    assert 'framing' in tool_map['render_asset_views'].inputSchema['properties']
    assert 'pairs' in tool_map['inspect_mesh_contacts'].inputSchema['properties']
    assert 'regions' in tool_map['inspect_mesh_contacts'].inputSchema['properties']
    assert 'Compare selected regions of a skinned character' in (resource_dir('assets')/'docs'/'scene_workbench.md').read_text(encoding='utf-8')
    assert normalize_regions({'hand':dict(object='Actor',vertex_groups=['hand']),
        'prop':dict(object='Prop')},[['hand','prop']])['hand']['min_weight']==.5
    assert 'keys' in tool_map['retime_animation'].inputSchema['properties']
    assert 'fps' in tool_map['resample_animation'].inputSchema['properties']
    assert 'complete spine mapping' in tool_map['retarget_motion_asset'].description
    assert tool_map['retarget_animation'].inputSchema['properties']['object_mode']['default']=='reject'
    assert 'effector_map' in tool_map['retarget_motion_asset'].inputSchema['properties']
    current=Session(session_id='b'*32,engine_preference='fallback',rig_name='r15_native',fps=30)
    current.plan=Plan(rig='r15_native',fps=30,beats=[Beat('a',t=0,dur=0),
        Beat('hit',t=.3,dur=0,joints={'Head':[0,25,0]},tags=['effector:RightHand']),Beat('z',t=.8,dur=0)],
        markers=[MarkerSpec('hit','Hit','1'),MarkerSpec('hit','VFX','spark'),MarkerSpec('hit','VFX','spark')])
    current.mark_dirty();source_plan=current.plan.to_dict()
    retarget_current(current,'r6_classic',root_scale=1)
    program,bake=current.ensure_solved()
    assert len(bake.joints)==6 and program.hits[0]['effector']=='Right Arm'
    assert current.plan.metadata['source_plan']==source_plan
    assert current.plan.metadata['retarget_source_rig']['root_joint']=='LowerTorso'
    assert len(program.markers)==3
    current.engine.close()
    for rig_name in ('r6_classic','r15_native'):
        rig = library.rig(rig_name)
        chest = 'Torso' if rig_name=='r6_classic' else 'UpperTorso'
        pose = {rig.root_joint:[0,25,0],chest:[45,15,20]}
        source = Plan(rig=rig_name, beats=[Beat('a',t=0,dur=0,joints=pose),Beat('b',t=.2,dur=0,joints=pose)])
        program = compile_plan(source,library)
        engine = FallbackEngine();engine.new_scene(rig.raw,source.fps);engine.solve(program);bake=engine.bake()
        adapted = retarget(source,bake,rig,rig,root_scale=1,program=program)
        assert adapted.metadata['retarget']['torso_adaptation']['reason']=='complete_spine_mapping'
        assert max(K.q_angle_deg(bake.local_quats[j][f],beat.joint_quaternions[j])
                   for f,beat in enumerate(adapted.beats) for j in rig.order)<1e-5
    assert 'Increase contact sampling without changing the clock' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'landmarks' in tool_map['find_motion_transition'].inputSchema['properties']
    assert 'subsamples' in tool_map['inspect_motion_landmarks'].inputSchema['properties']
    assert 'candidates' in tool_map['evaluate_motion_transitions'].inputSchema['properties']
    assert 'regions' in tool_map['inspect_model_regions'].inputSchema['properties']
    assert 'supports' in tool_map['fit_model_supports'].inputSchema['properties']
    assert 'root_position' in tool_map['fit_model_supports'].description
    assert 'root_movement' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'stage' in tool_map['add_pose_layer'].inputSchema['properties']
    assert tool_map['assemble_sequence'].inputSchema['properties']['object_mode']['default'] == 'reject'
    assert 'planar' in tool_map['assemble_sequence'].description
    assert 'canonical world' in tool_map['set_root_motion'].description
    assert 'measured native part bounds' in tool_map['fit_model_ground'].description
    assert "fade_placement='outside'" in tool_map['lock_feet'].description
    assert 'hit-pause samples stay fixed' in tool_map['condition_loop'].description
    raw_melee=build_study('melee',library.rig('r6_classic'),fps=30)
    raw_program=compile_plan(raw_melee,library)
    raw_engine=FallbackEngine();raw_engine.new_scene(library.rig('r6_classic').raw,30);raw_engine.solve(raw_program)
    fitted_melee=fit_surface_ground(raw_melee,raw_program,raw_engine.bake(),library.rig('r6_classic'),library,
        clearance=.002,smooth_seconds=.1,subsamples=4)
    fitted_report=fitted_melee.metadata['surface_ground_fit']
    assert fitted_report['measurement_kind']=='oriented_part_bounds' and fitted_report['minimum_clearance']>=.002-1e-8
    assert fitted_melee.metadata['surface_fit_source']==raw_melee.to_dict()
    assert tool_map['fit_model_ground'].inputSchema['properties']['mode']['default']=='lift'
    supported_melee=fit_surface_ground(raw_melee,raw_program,raw_engine.bake(),library.rig('r6_classic'),library,
        clearance=.002,subsamples=4,mode='support')
    assert supported_melee.metadata['surface_ground_fit']['max_lowering']>0
    assert 'root_alignment="planar"' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    for rig_name in ('r6_classic','r15_native'):
        standing=Plan(rig=rig_name,beats=[Beat('a',t=0,dur=0,root_offset=[0,.4,0]),
            Beat('z',t=1,dur=0,root_offset=[0,.4,-1])])
        rising=Plan(rig=rig_name,beats=[Beat('a',t=0,dur=0,root_offset=[0,-1,0]),
            Beat('z',t=1,dur=0,root_offset=[0,0,-1])])
        grounded=assemble('grounded',[dict(plan=standing.to_dict()),dict(plan=rising.to_dict(),
            transition=.2,root_alignment='planar',root_blend='velocity')],library,rig_name)
        engine=FallbackEngine();engine.new_scene(library.rig(rig_name).raw,grounded.fps)
        engine.solve(compile_plan(grounded,library));assert engine.bake().root_pos[-1][1]==0
        stopped=Plan(rig=rig_name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('hit',t=31/60,dur=0),Beat('z',t=1,dur=0)],
            hit_pauses=[HitPause('hit',2,0)],root_motion=[RootMotionSeg('drift','a','z',(0,0,-6),'linear','both')])
        compiled=compile_plan(stopped,library);engine.solve(compiled);baked=engine.bake()
        assert baked.root_pos[31]==baked.root_pos[32]==baked.root_pos[33]
        samples=build_combat_config(compiled,stopped,library)['rootMotion']['samples']
        assert len(samples)==63 and samples[31]['offset']==samples[32]['offset']==samples[33]['offset']
        stopped.smooth_root=True
        compiled=compile_plan(stopped,library);engine.solve(compiled);baked=engine.bake()
        assert baked.root_pos[31]==baked.root_pos[32]==baked.root_pos[33]
        assert baked.root_pos[31]==dict(compiled.gameplay_root)[31]
    for name in ('find_motion_transition', 'evaluate_motion_transitions'):
        assert tool_map[name].inputSchema['properties']['object_mode']['default'] == 'reject'
    for name in ('inspect_motion_landmarks', 'evaluate_motion_transitions'):
        assert 'contacts' in tool_map[name].inputSchema['properties']
    assert 'Measure a grip or planted point relative to a scene object' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Keep shared scene objects through a sequence' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'layer_id' in tool_map['add_pose_layer'].inputSchema['properties']
    assert {'mode','weight','weight_keys','rotation_space'} <= set(tool_map['add_pose_layer'].inputSchema['properties'])
    assert 'Direct a rotation in the scene while the character turns' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'Replace part of a performance and blend back' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert 'aim_axis' in tool_map['set_object_constraints'].description
    assert 'position_axes' in tool_map['set_object_constraints'].description
    assert 'position_offsets' in tool_map['set_object_constraints'].description
    displaced=ObjectTrack(dict(position=[1,2,3],position_offsets=[dict(time=0,offset=[0,0,0]),
        dict(time=1,offset=[.4,0,0],ease='quad_in')]))
    assert displaced.sample(.5,1)[0]==(1.1,2.,3.)
    assert 'Steer body position without erasing other motion' in (resource_dir('assets')/'docs'/'motion_authoring.md').read_text(encoding='utf-8')
    assert tool_map['export_for_roblox'].inputSchema['properties']['position_tolerance']['default']==.002
    format_schema=tool_map['export_for_roblox'].inputSchema['properties']['formats']
    assert any(item.get('items',{}).get('enum')==['json','fbx','blend']
               for item in format_schema.get('anyOf',[format_schema]))
    plan = Plan(name="wheel_r6", rig="r6_classic", beats=[Beat("a", t=0, dur=0),
        Beat("b", t=1, dur=0, joints={"Right Arm": [60, 0, 0]})],
        markers=[MarkerSpec("b", "VFX", "pulse"), MarkerSpec("b", "VFX", "pulse")])
    program = compile_plan(plan, library)
    layered,identifier=edit_contact_layer(plan,[dict(time=0,joints={'Head':[0,20,0]})],library,'gaze')
    layer_program=compile_plan(layered,library)
    layer_engine=FallbackEngine();layer_engine.new_scene(library.rig(plan.rig).raw,plan.fps);layer_engine.solve(layer_program)
    assert identifier=='gaze' and len(layered.pose_layers)==1
    assert K.q_angle_deg(layer_engine.bake().local_quats['Head'][30],K.q_from_euler_deg([0,20,0]))<1e-5
    assert layer_program.markers==program.markers and layer_program.fk_keys==program.fk_keys
    restored,_=edit_contact_layer(layered,[],library,'gaze')
    assert restored.to_dict()==plan.to_dict()
    replacement,_=edit_contact_layer(layered,[dict(time=0,joints={'Head':[0,80,0]})],library,'replace',
        mode='override',weight=.5,weight_keys=[dict(time=0,weight=0),dict(time=.5,weight=1),dict(time=1,weight=0)])
    layer_engine.solve(compile_plan(replacement,library))
    replacement_bake=layer_engine.bake()
    assert K.q_angle_deg(replacement_bake.local_quats['Head'][30],K.q_from_euler_deg([0,50,0]))<1e-5
    assert K.q_angle_deg(replacement_bake.local_quats['Head'][0],K.q_from_euler_deg([0,20,0]))<1e-5
    aimed=Plan.from_dict(plan.to_dict())
    aimed.constraints=[dict(id='gaze',kind='aim',joint='Head',from_beat='a',to_beat='b',
        offset=K.vadd(library.rig(plan.rig).pivot('Head'),[2,0,-3]),max_angle_deg=60,fade_in=.2,fade_out=.2)]
    aim_program=compile_plan(aimed,library)
    layer_engine.solve(aim_program)
    assert layer_engine.bake().diagnostics[0]['status']=='passed'
    assert layer_engine.bake().diagnostics[0]['max_applied_angle_deg']>30
    rig = library.rig(plan.rig)
    engine = FallbackEngine()
    engine.new_scene(rig.raw, plan.fps)
    engine.solve(program)
    files = export_all(str(installed.parent/"export"), engine.bake(), program, plan, library, rig)
    timeline = json.loads(Path(files["cues_json"]).read_text())
    assert len(timeline["cues"]) == 2
    kit=ET.parse(files['cue_runtime_rbxmx'])
    assert [s.text for s in kit.findall(".//ProtectedString[@name='Source']")][0] == expected[2]
    assert Path(files['cue_runtime_guide']).is_file()
    animation=json.loads(Path(files['anim_json']).read_text(encoding='utf-8'))
    assert animation['stats']['pre_serialization_max_position_error']<=.002
    assert animation['cue_end_marker']==timeline['end_marker']
    assert sum(m['name']==timeline['end_marker']['name'] for m in animation['markers'])==1
    support = Plan(rig='r6_classic',fps=60,beats=[Beat('a',t=0,dur=0),
        Beat('b',t=1,dur=0,root_offset=[0,.3,-.3],ease='linear')],
        foot_locks=[FootLock('left','a','b',root_adjustment='vertical')])
    engine.new_scene(rig.raw,support.fps);engine.solve(compile_plan(support,library))
    assert engine.bake().diagnostics[0]['max_error'] < 1e-8
    for name in ('r6_classic','r15_native'):
        rig=library.rig(name)
        measured=regions_for_rig({'tip':dict(joints=[rig.chains['arm_l']['effector']],plane_normal=[0,2,0],
            track_vertex=dict(mesh='Original',vertex=7))},rig)
        assert measured['tip']['track_vertex']==dict(mesh='Original',vertex=7)
        assert measured['tip']['plane_normal']==(0,1,0)
        normalized=validate_rig(rig.raw)
        assert json.dumps(normalized,sort_keys=True)==json.dumps(validate_rig(normalized),sort_keys=True)
        tip=rig.chains['leg_l']['joints'][0]
        pose_source=Plan(rig=name,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=.5,dur=0,ease='linear',joints={tip:[60,0,0]}),
            Beat('z',t=1,dur=0,ease='linear',joints={tip:[0,0,0]})])
        pose_target=Plan(rig=name,beats=[Beat('a',t=0,dur=0,joints={tip:[60,0,0]}),Beat('z',t=1,dur=0)])
        pose_program=compile_plan(pose_source,library)
        engine.new_scene(rig.raw,60);engine.solve(pose_program)
        point_map={'tip':dict(joint=tip,offset=[0,-2,0])}
        inspected=inspect_landmarks(rig,engine.bake(),point_map,subsamples=2)
        assert inspected['sample_count']==121 and inspected['aggregate']['peak_speed']>0
        evaluated=evaluate_transitions(pose_source,pose_program,engine.bake(),pose_target,library,
            [dict(incoming_settings=dict(transition=.2))],point_map)
        assert evaluated['all_evaluated'] and evaluated['candidates'][0]['frames']==109
        match=find_transition(pose_source,pose_program,engine.bake(),pose_target,library,[.25,.75],[0,0],
            {'tip':dict(joint=tip,offset=[0,-2,0])},transition=0,velocity_weight=0)['candidates'][0]
        assert match['outgoing_end_time']==.5 and match['position_rms']<1e-8
        windowed=assemble('windowed',[dict(plan=pose_source.to_dict(),transition=0,**match['outgoing_settings']),
            dict(plan=pose_target.to_dict(),**match['incoming_settings'])],library,name)
        assert compile_plan(windowed,library).frames==91
        turn=Plan(rig=name,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0,joints={rig.root_joint:[0,90,0]})])
        steady,_=edit_contact_layer(turn,[dict(time=0,joints={'Head':[0,0,0]})],library,'steady',
            mode='override',rotation_space='world')
        engine.new_scene(rig.raw,60);engine.solve(compile_plan(steady,library))
        assert K.q_angle_deg(engine.bake().local_quats['Head'][-1],K.q_from_euler_deg([0,-90,0]))<1e-5
        travel=Plan(rig=name,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0,root_offset=[0,0,-2])],
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-2])])
        sequence=assemble('heading_check',[dict(plan=turn.to_dict(),transition=0),
            dict(plan=travel.to_dict(),transition=.2,heading_alignment='match')],library,name)
        sequence_program=compile_plan(sequence,library)
        engine.new_scene(rig.raw,60);engine.solve(sequence_program);sequence_bake=engine.bake()
        assert K.vdist(sequence_bake.root_pos[-1],[-2,0,0])<1e-8
        assert K.vdist(sequence_program.gameplay_root[-1][1],[-2,0,0])<1e-8
        assert K.q_angle_deg(sequence_bake.local_quats[rig.root_joint][-1],K.q_from_euler_deg([0,90,0]))<1e-5
        scene_source=Plan.from_dict(travel.to_dict())
        scene_source.objects={'guide':dict(position=[1,0,0]),
                              'held':dict(parent_joint=rig.chains['arm_r']['effector'],position=[.2,-.4,0])}
        scene_sequence=assemble('shared_scene',[dict(plan=scene_source.to_dict(),repeat=2,transition=0,
            heading_offset_deg=90)],library,name,object_mode='match')
        assert set(scene_sequence.objects)=={'guide','held'}
        assert len(scene_sequence.objects['guide']['keys'])==121
        assert K.vdist(ObjectTrack(scene_sequence.objects['guide']).sample(120,60)[0],[-2,0,-1])<1e-8
        assert K.vdist(ObjectTrack(scene_sequence.objects['held']).sample(120,60)[0],[.2,-.4,0])<1e-8
        assert scene_sequence.objects['held']['parent_joint']==rig.chains['arm_r']['effector']
        scene_program=compile_plan(scene_source,library)
        engine.new_scene(rig.raw,60);engine.solve(scene_program);scene_bake=engine.bake()
        grip_points={'grip':dict(joint=rig.chains['arm_r']['effector'],offset=[.2,-.4,0])}
        grip_contacts={'held':dict(landmark='grip',target_object='held',tolerance=1e-8)}
        shared_match=find_transition(scene_source,scene_program,scene_bake,scene_source,library,
            [.5,.5],[.2,.2],grip_points,object_mode='match',top_k=1)
        assert shared_match['assembly_settings']==dict(object_mode='match')
        shared_metrics=evaluate_transitions(scene_source,scene_program,scene_bake,scene_source,library,
            shared_match['candidates'],grip_points,contacts=grip_contacts,**shared_match['assembly_settings'])
        assert shared_metrics['all_evaluated']
        assert shared_metrics['candidates'][0]['metrics']['scene_contacts']['held']['within_tolerance']
        duration=(sequence_bake.frames-1)/60
        changed=retime(sequence,sequence_program,sequence_bake,
            [dict(time=0,source_time=0,speed=1),dict(time=duration*2,source_time=duration,speed=0)],library)
        changed_program=compile_plan(changed,library)
        engine.new_scene(rig.raw,60);engine.solve(changed_program);changed_bake=engine.bake()
        assert changed_bake.frames==sequence_bake.frames*2-1
        assert K.vdist(changed_bake.root_pos[-1],sequence_bake.root_pos[-1])<1e-8
        assert K.vdist(changed_program.gameplay_root[-1][1],sequence_program.gameplay_root[-1][1])<1e-8
        point=list(rig.pivot(rig.root_joint));point[1]+=.2
        target_track=dict(keys=[dict(time=0,position=rig.pivot(rig.root_joint)),
            dict(time=1,position=point,ease='cubic_in_out')])
        guided=Plan(rig=name,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],objects={'guide':target_track},
            constraints=[dict(id='guided_body',kind='root_position',joint=rig.root_joint,target_object='guide',
                from_beat='a',to_beat='z',max_root_adjustment=.5)])
        engine.new_scene(rig.raw,60);engine.solve(compile_plan(guided,library))
        assert K.vdist(engine.bake().root_pos[15],(0,.0125,0))<1e-8
        assert abs(ObjectTrack(target_track).sample(15,60)[0][1]-rig.pivot(rig.root_joint)[1]-.0125)<1e-8
        body=Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            constraints=[dict(id='body',kind='root_position',joint=rig.root_joint,offset=point,
                from_beat='a',to_beat='z',max_root_adjustment=.3,fade_in=.25,fade_out=.25)])
        engine.new_scene(rig.raw,60);engine.solve(compile_plan(body,library))
        assert engine.bake().diagnostics[0]['max_error']<1e-8
        body.beats[0].root_offset=[0,-.1,0]
        body.beats[1].root_offset=[0,-.3,.2]
        body.constraints[0].update(position_axes=['x'],offset=[.1,1000,1000])
        engine.solve(compile_plan(body,library));steered=engine.bake()
        assert steered.diagnostics[0]['max_error']<1e-8
        assert abs(steered.root_pos[30][0]-.1)<1e-8
        assert steered.root_pos[0][1]==-.1 and steered.root_pos[-1][1]==-.3
        assert steered.root_pos[-1][2]==.2
        skin_body=Plan(rig=name,fps=30,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            objects={'surface':dict(position=list(rig.pivot(rig.root_joint)))},
            constraints=[dict(id='body_skin',kind='root_position',joint=rig.root_joint,target_object='surface',
                position_axes=['y'],from_beat='a',to_beat='z',fade_in=.1,fade_out=.1)])
        specs=support_specs({'body':dict(constraint_id='body_skin',joints=[rig.root_joint])},compile_plan(skin_body,library),rig)
        assert specs['body']['constraint_kind']=='root_position' and specs['body']['position_axes']==['y']
        moved=[(0,0,0)]+[(0,.04,0)]*29+[(0,0,0)]
        fitted_root=root_fit_movement(specs,[(0,0,0)]*31,moved,.1)
        assert fitted_root['policy']=='bounded_body_placement' and fitted_root['maximum_displacement']==.04
        chain=rig.chains['arm_l'];eff=chain['effector'];offset=chain.get('effector_offset',[0,0,0])
        target=K.vadd(rig.pivot(eff),K.qrot(K.q_from_euler_deg([30,0,0]),offset))
        if len(chain['joints'])==2:target=K.vadd(target,(0,.2,-.2))
        hand=Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            constraints=[dict(id='hand',kind='position',chain='arm_l',offset=target,from_beat='a',to_beat='z',
                blend_space='effector',approach_offset=[0,.1,-.1],pole_joint=rig.root_joint,fade_in=.2,fade_out=.2)])
        engine.new_scene(rig.raw,60);engine.solve(compile_plan(hand,library))
        assert engine.bake().diagnostics[0]['max_error']<1e-8
        assert 'max_transition_path_error' in engine.bake().diagnostics[0]
        shift=build_study('weight_shift',rig,fps=30)
        prog=compile_plan(shift,library)
        engine.new_scene(rig.raw,shift.fps);engine.solve(prog)
        checked=review(engine.bake(),prog,shift,rig)
        assert checked['mechanical_status']=='passed',checked['findings']
        if name=='r6_classic':
            for lock in shift.foot_locks:lock.root_adjustment='pose'
            pose_program=compile_plan(shift,library)
            engine.new_scene(rig.raw,shift.fps);engine.solve(pose_program)
            pose_bake=engine.bake()
            assert review(pose_bake,pose_program,shift,rig)['mechanical_status']=='passed'
            assert K.vdist(pose_bake.root_pos[0],pose_bake.root_pos[-1])<1e-8
            assert all('root_correction_motion' in d for d in pose_bake.diagnostics if d.get('source')=='foot_lock')
            melee=build_study('melee',rig,fps=60)
            melee.foot_locks=[FootLock('left','guard','settle',ground_y=0,contact_point='support',
                root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,tolerance=.002)]
            engine.solve(compile_plan(melee,library));supported=engine.bake()
            support_diagnostic=next(d for d in supported.diagnostics if d.get('source')=='foot_lock')
            assert support_diagnostic['root_correction_motion']['peak_acceleration']<150
            assert min(s['minimum_y'] for s in measure_part_ground(rig,supported,1)['samples'])>=-1.1e-8
            assert not next(d for d in supported.diagnostics if d.get('source')=='rigid_swing')['fixed_pose_failed_frames']
            contact=next(d['resolved_contact'] for d in supported.diagnostics if d.get('source')=='foot_lock')
            joined=assemble('packaged_bound_support',[dict(plan=melee.to_dict(),repeat=2,transition=0)],library,rig.name,fps=60)
            joined_program=compile_plan(joined,library);engine.solve(joined_program);joined_bake=engine.bake()
            assert not joined_program.locks and not joined_bake.diagnostics
            assert (rig.chains['leg_l']['effector'],tuple(contact['effector_offset']),None) in measurement_points(rig,joined_program,joined_bake)
            assert build_anim_json(joined_bake,joined_program,joined,rig)['stats']['position_checked_part_corners']==48
            flat=Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
                foot_locks=[FootLock(side,'a','z',ground_y=0,contact_point='support',root_adjustment='pose',
                    max_root_adjustment=.65,swing_clearance=.01,fade_in=.4,fade_out=.4) for side in ('left','right')])
            engine.solve(compile_plan(flat,library));flat_bake=engine.bake()
            assert max(K.q_angle_deg(q,K.IDENTITY) for j in ('Left Leg','Right Leg') for q in flat_bake.local_quats[j])<1e-4
            fade=build_study('melee',rig,fps=60)
            fade.foot_locks=[FootLock('left','anticipation','recover',ground_y=0,contact_point='support',
                root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,fade_in=.1,fade_out=.1)]
            engine.solve(compile_plan(fade,library));faded=engine.bake()
            diagnostic=next(d for d in faded.diagnostics if d.get('source')=='foot_lock')
            assert diagnostic['root_correction_motion']['peak_acceleration']<300 and diagnostic['max_error']<1e-8
            fade.fps=30;fade.foot_locks[0].tolerance=.002
            slow_program=compile_plan(fade,library);engine.new_scene(rig.raw,30);engine.solve(slow_program);slow=engine.bake()
            assert any(f['gate']=='interpolated_contacts' for f in review(slow,slow_program,fade,rig)['findings'])
            refined=resample(fade,slow_program,slow,120,library);dense_program=compile_plan(refined,library)
            engine.new_scene(rig.raw,120);engine.solve(dense_program);dense=engine.bake()
            assert review(dense,dense_program,refined,rig)['stats']['interpolated_contacts'][0]['max_error']<.001
            assert (dense.frames-1)/dense.fps==(slow.frames-1)/slow.fps
            assert [(m.frame,m.name,m.value) for m in dense_program.markers]==[(m.frame*4,m.name,m.value) for m in slow_program.markers]
    data = dict(status="passed", version=animation_mcp.__version__, tool_count=len(tools),
                checks=["Isolated Python imports extracted wheel, not editable checkout",
                        "R6 and measured native R15 profiles load from packaged assets",
                        "Measured pivot-relative foot heights are inferred and explicit scene planes survive validation",
                        "Native ground fitting runs from measured part bounds and retains the editable source performance",
                        "Authoring guide and six Blender helpers are present",
                        "Skin-region inspection and bounded surface support tools are packaged and documented",
                        "Body-surface specifications and bounded root placement execute for R6/R15 profiles; actual skin measurement is verified separately",
                        "R6/R15 region validation and stable rig identity execute from the isolated wheel",
                        "Optional external-runtime Kimodo converter is packaged without importing it",
                        "Packaged plugin contains the exact UI, AnimationIO and cosmetic cue runtime sources",
                        "Cue exports contain an inert module kit and matched final-frame transport",
                        "Fallback R6 solve/export preserves two identical VFX events",
                        "Packaged R6 support fitting retains sub-degree rotations and fixed limb length",
                        "Packaged R6 and R15 weight shifts pass contact, clearance and loop checks",
                        "Pose-aware rigid support modules and plan options execute from the wheel",
                        "Rigid root cap/clearance intersection, editable correction smoothing, loop closure and correction-motion diagnostics execute from the wheel",
                        "Global support velocity/acceleration smoothing reduces the packaged R6 strike correction below 150 studs/s^2 without changing its source acting",
                        "Fading R6 contacts retain clear solved blends and do not receive a free-foot lifting margin",
                        "Zero-strength contact boundaries remain fixed and the packaged faded R6 strike stays below 300 studs/s^2 of added root acceleration",
                        "Contact review honors declared between-key tolerances and denser R6 resampling reduces drift while retaining duration and cue timing",
                        "Retargeting a complete R6 or R15 spine preserves its source rotations and reports the effective torso policy",
                        "Current edited motion retargets directly onto R6 and retains its source rig, source plan and duplicate cues with destination hit bindings",
                        "Free-leg clearance uses the actual floor even when the source animation intrudes",
                        "Measured part bounds protect composed exports after contact diagnostics have been baked away",
                        "R6 and R15 bounded body contacts execute from the wheel and are documented",
                        "Complete floor samples are required by the packaged guard and supported-rest workflow is documented",
                        "R6 and R15 selected-axis body steering preserves independent authored motion",
                        "R6 and R15 world-space pose layers keep head orientation through parent turns",
                        "Effector-space contact approaches execute for R6 and R15 from the wheel",
                        "R6 and R15 sequence facing, visual travel and gameplay travel align from the wheel",
                        "R6 and R15 shared object tracks retain world placement and local attachments through repeated sequences",
                        "Shared-scene search settings and actual target-relative grip metrics execute for R6/R15 from the isolated wheel",
        "Monotone tempo controls retime R6 and R15 pose and both root tracks from the wheel",
        "R6 and R15 landmark searches select explicit source windows from the wheel",
        "Actual R6 and R15 point metrics and cached transition evaluation execute from the isolated wheel",
        "R6 and R15 contacts follow indexed eased object targets from the isolated wheel",
                        "Evaluated mesh contact inspection and spatial export tolerance are advertised",
                        "Weighted skin-region contact selection validates from the isolated wheel and is documented",
                        "Exported world-point reduction error stays within the default sampled budget",
                        "Export schema advertises only JSON, FBX and BLEND",
                        "Native landmark and following-camera schemas are present",
                        "A client is listed the short tool set and every tool tool_surface names is registered",
                        "animate draws a clip and its viewer page from the wheel's bundled examples and assets",
                        "export_game_pack builds a model from the wheel's bundled Roblox files" if packed
                        else "SKIPPED: export_game_pack (Lune is not on PATH)"])
    report.write_text(json.dumps(data, indent=2), encoding="utf-8")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--output", type=Path, help="Keep a checkpoint's package report separate from other builds")
    args = parser.parse_args()
    wheel = args.wheel.resolve()
    root = Path(__file__).resolve().parents[1]
    # not under exports/: that folder is the user's work
    output = args.output.resolve() if args.output else root/"animmcp-scratch"/"verify_wheel"
    output.mkdir(parents=True, exist_ok=True)
    report = output/"report.json"
    compared=[]
    with tempfile.TemporaryDirectory(prefix="wheel-", dir=output) as folder:
        base = Path(folder)
        installed = base/"installed"
        with zipfile.ZipFile(wheel) as archive:
            sources={f'animation_mcp/{p.relative_to(root/"server/animation_mcp").as_posix()}':p
                     for p in (root/"server/animation_mcp").rglob('*.py')}
            config=tomllib.loads((root/'pyproject.toml').read_text(encoding='utf-8'))
            includes=config['tool']['hatch']['build']['targets']['wheel']['force-include']
            for source,destination in includes.items():
                p=root/source
                if p.is_file():sources[destination]=p
                else:
                    sources.update({f'{destination}/{f.relative_to(p).as_posix()}':f
                                    for f in p.rglob('*') if f.is_file()})
            for destination,source in sources.items():
                assert archive.read(destination)==source.read_bytes(),f'Stale packaged file: {destination}'
                compared.append(destination)
            for member in archive.namelist():
                assert (installed/member).resolve().is_relative_to(installed.resolve())
            archive.extractall(installed)
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANIMMCP_")}
        env.update(ANIMMCP_WORKSPACE=str(base/"workspace"), ANIMMCP_STATE_DIR=str(base/"state"/"sessions"),
                   ANIMMCP_ENGINE="fallback")
        subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--child", str(installed), str(report)],
                       cwd=base, env=env, stdin=subprocess.DEVNULL, check=True, timeout=600)
    data = json.loads(report.read_text(encoding="utf-8"))
    data.update(wheel=str(wheel), sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(), size_bytes=wheel.stat().st_size)
    data['source_files_compared']=len(compared)
    data['checks'].append('Every Python module and configured bundled resource exactly matches the current source bytes')
    report.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
