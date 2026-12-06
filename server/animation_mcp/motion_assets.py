"""Public asset workflow: inspect, import faithfully, adopt and retarget."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from . import blender_jobs as jobs
from .library import RigProfile, Library
from .schemas import Plan
from .compiler import compile_plan
from .engine_fallback import FallbackEngine


def imported_result(job_id):
    receipt=jobs.status(job_id)
    if receipt['status']!='complete':
        raise ValueError(f"Import job is {receipt['status']}; inspect get_blender_job first")
    path=Path(receipt.get('result_file',str(Path(receipt['output_directory'])/'result.json')))
    artifact=next((a for a in receipt.get('artifacts',[]) if Path(a['path'])==path),None)
    if not artifact or jobs.file_hash(path)!=artifact['sha256']:
        raise ValueError('Import result changed after the job completed')
    data=json.loads(path.read_text(encoding='utf-8'))
    if data.get('schema')!='animmcp-motion-asset/1':
        raise ValueError('Job does not contain an imported motion asset')
    return data


def motion_result(job_id=None, motion_file=None, expected_sha256=None):
    if bool(job_id) == bool(motion_file):
        raise ValueError('Choose exactly one completed import job_id or joint-motion motion_file')
    if motion_file:
        from .motion_data import load_joint_motion
        return load_joint_motion(motion_file, expected_sha256=expected_sha256)
    if expected_sha256 is not None:
        raise ValueError('expected_sha256 applies to motion_file; job results already use their receipt hash')
    return imported_result(job_id)


def retarget_current(session, rig, *, rig_profile=None, joint_map=None, root_scale=None,
                     ground_mode='none', torso_mode='landmarks', rigid_leg_strategy='upper_segment', name=None,
                     effector_map=None, object_mode='reject'):
    """Prepare the complete edited solve before atomically switching its rig."""
    from .retarget import retarget
    plan = session.require_plan()
    source = session.lib.rig(plan.rig)
    target_library = copy.copy(session.lib)
    target_library._rigs = dict(session.lib._rigs)
    target = RigProfile.load(rig_profile) if rig_profile is not None else target_library.rig(rig)
    if target.name != rig:
        raise ValueError('rig must match the supplied rig_profile name')
    if object_mode not in ('reject','bake'):
        raise ValueError('object_mode must be reject or bake')
    if plan.objects and object_mode == 'reject':
        raise ValueError('Scene objects need explicit adaptation; object_mode="bake" keeps their solved character influence and omits destination object tracks')
    program, bake = session.ensure_solved()
    source_binding = session.provenance()
    character = copy.deepcopy(plan)
    character.objects = {}
    result = retarget(character, bake, source, target, joint_map=joint_map, root_scale=root_scale,
                      ground_mode=ground_mode, torso_mode=torso_mode, rigid_leg_strategy=rigid_leg_strategy,
                      name=name, program=program, effector_map=effector_map)
    # The source geometry is essential if both profiles happen to share a name.
    # Keep it alongside the existing full semantic source plan for reconstruction.
    result.metadata['source_plan'] = copy.deepcopy(plan.to_dict())
    result.metadata['retarget']['object_adaptation'] = dict(mode=object_mode, omitted_tracks=list(plan.objects),
        scope='Object-driven character motion is baked; destination objects, props and VFX need separate scene adaptation')
    result.metadata['retarget_source_rig'] = copy.deepcopy(source.raw)
    result.metadata['retarget_source_session'] = {key:source_binding[key]
                                                 for key in ('session_id','revision','source_hash')}
    target_library._rigs[target.name] = target
    compiled = compile_plan(result, target_library)
    session.lib._rigs[target.name] = target
    session.rig_name, session.fps, session.plan = target.name, result.fps, result
    session.mark_dirty()
    return dict(name=result.name, source_rig=source.name, rig=target.name, frames=compiled.frames,
                seconds=(compiled.frames-1)/compiled.fps, adaptation=result.metadata['retarget'],
                source_revision=source_binding['revision'], limits=result.metadata['topology_limit'],
                next='solve, refit destination contacts and review the actual destination model')


def _finish_job(job, timeout_seconds):
    """Wait for a Blender job this tool started; return its receipt."""
    import time
    deadline=time.monotonic()+timeout_seconds
    while True:
        receipt=jobs.status(job['job_id'])
        if receipt['status']!='running':
            break
        if time.monotonic()>deadline:
            raise ValueError(f"Blender job {job['job_id']} is still running after {timeout_seconds} s; "
                             'poll get_blender_job, then use retarget_motion_asset with that job_id')
        time.sleep(.25)
    if receipt['status']!='complete' or receipt.get('exit_code') not in (0,None):
        raise ValueError(f"Blender job {job['job_id']} {receipt['status']}: read its log at {receipt.get('log')}")
    return receipt


def _only(kind, found, asked, describe=str):
    """The asked item, or the single one present. Choosing between several is left to the caller."""
    names=[describe(x) for x in found]
    if asked is not None:
        if asked not in names:
            raise ValueError(f'{kind} {asked!r} is not in the file; it has: {names}')
        return asked
    if len(names)!=1:
        raise ValueError(f'The file has {len(names)} {kind}s; pass {kind}= one of: {names}')
    return names[0]


def _rig_name(path):
    import re
    return ('src_'+re.sub(r'[^A-Za-z0-9_]+','_',path.stem).strip('_'))[:60]


def read_generated_motion(path, *, action=None, armature=None, root_bone=None, fps=60,
                          source_forward='negative_y', provenance=None, timeout_seconds=180):
    """(imported-motion result, import job id or None) for a clip file. Joint-motion
    JSON is read directly; FBX, GLB/glTF and BVH go through Blender: a catalog job,
    then a measured import of the one chosen action."""
    path=Path(path).resolve()
    if not path.is_file():
        raise ValueError(f'No such file: {path}')
    if path.suffix.lower()=='.json':
        return motion_result(motion_file=str(path)),None
    code='from motion_assets import catalog\nresult=catalog('+repr(str(path))+')'
    receipt=_finish_job(jobs.submit(None,code,'Inspect generated motion',operation='inspection'),timeout_seconds)
    catalog=json.loads((Path(receipt['output_directory'])/'result.json').read_text(encoding='utf-8'))
    armature=_only('armature',catalog['armatures'],armature,lambda a:a['name'])
    action=_only('action',catalog['actions'],action,lambda a:a['name'])
    roots=next(a for a in catalog['armatures'] if a['name']==armature)['roots']
    if root_bone is None and len(roots)!=1:
        raise ValueError(f'The armature has {len(roots)} root bones; pass root_bone= one of: {roots}')
    settings=dict(path=str(path),action_name=action,rig_name=_rig_name(path),root_bone=root_bone or roots[0],
                  armature=armature,fps=fps,units_scale=1.,source_forward=source_forward,loop=False,
                  provenance=provenance,chains=None)
    code='from motion_assets import extract\nresult=extract(**'+repr(settings)+')'
    job=jobs.submit(None,code,'Import generated motion: '+action,operation='animation')
    _finish_job(job,timeout_seconds)
    return imported_result(job['job_id']),job['job_id']


def register(mcp, registry, S, session_tool, new_session_tool):
    @session_tool()
    def retarget_animation(rig: str, rig_profile: dict | None = None, joint_map: dict | None = None,
                           root_scale: float | None = None, ground_mode: str = 'none',
                           torso_mode: str = 'landmarks', rigid_leg_strategy: str = 'upper_segment',
                           name: str | None = None, effector_map: dict | None = None,
                           object_mode: str = 'reject') -> dict:
        """Adapt the CURRENT EDITED performance to another measured rig in this session.
        Includes solved acting layers, IK, contact corrections, choreography, cue
        multiplicity, existing hit pauses and scaled visual/gameplay root travel.
        Use rig from list_rig_profiles, or supply a measured rig_profile with that
        exact name. joint_map maps exact destination names to source names when
        automatic humanoid mapping cannot cover the destination topology.
        Measured hit selectors follow mapped destination joints. effector_map
        can explicitly map source hit selectors to destination joints/aliases.
        Unrepresented measured effectors require that choice. Game-owned selectors
        unknown to the source rig remain unchanged and are listed for review.
        Consumes the solved motion; destination contacts must be fitted again.
        Default object_mode='reject' requires a choice for scene objects.
        object_mode='bake' keeps their solved influence on the character and omits
        destination object tracks, listing them in adaptation.object_adaptation.
        Use this for source contact guides; props and VFX need separate scene
        adaptation. The complete source object tracks and constraints are retained.
        metadata.source_plan and retarget_source_rig preserve the complete editable
        source, including its original skin binding; retarget_source_session records
        the prior revision and source hash. Existing source revisions remain saved.
        Replaces this session's rig and plan only after destination compilation.
        No import/export round trip or reversion to the original asset is needed.
        R6 keeps its real rigid limbs. This does not invent omitted articulation
        or establish artistic quality. See retarget_motion_asset for the shared
        root_scale, ground_mode, torso_mode and rigid_leg_strategy choices."""
        return retarget_current(S, rig, rig_profile=rig_profile, joint_map=joint_map, root_scale=root_scale,
            ground_mode=ground_mode, torso_mode=torso_mode, rigid_leg_strategy=rigid_leg_strategy, name=name,
            effector_map=effector_map, object_mode=object_mode)

    @mcp.tool()
    def inspect_motion_asset(path: str) -> dict:
        """Inspect an existing GLB/glTF/FBX/BVH: exact armatures, bones, skinned
        meshes and actions with durations. Uses an isolated Blender job. Poll
        get_blender_job, then import_motion_asset with the selected action.
        Source models and motion must be supplied/downloaded with suitable rights."""
        code='from motion_assets import catalog\nresult=catalog('+repr(str(Path(path).resolve()))+')'
        return jobs.submit(None,code,'Inspect existing motion asset',operation='inspection')

    @mcp.tool()
    def import_motion_asset(path: str, action: str, rig_name: str, root_bone: str | None = None,
                            armature: str | None = None, fps: int = 60, units_scale: float = 1.,
                            source_forward: str = 'negative_y', loop: bool = False,
                            provenance: dict | None = None, chains: dict | None = None) -> dict:
        """Sample an authored clip into editable canonical poses, preserving elapsed
        time and measured rest transforms. source_forward is its direction AFTER
        Blender import. Choose pelvis as root_bone when a dummy scene root exists.
        units_scale converts source Blender units to desired character units.
        Pass provenance {source_page,author,license,license_url}. The original skin
        and materials are reused in previews. chains optionally declares exact
        arm_l/arm_r/leg_l/leg_r helpers: {joints:[upper,lower],effector:end,pole:[x,y,z]}.
        These must match the measured hierarchy. Non-root translation/scale that
        cannot be represented fails explicitly. Poll get_blender_job, then
        create_session_from_motion_asset or retarget_motion_asset."""
        settings=dict(path=str(Path(path).resolve()),action_name=action,rig_name=rig_name,
                      root_bone=root_bone,armature=armature,fps=fps,units_scale=units_scale,
                      source_forward=source_forward,loop=loop,provenance=provenance,chains=chains)
        code='from motion_assets import extract\nresult=extract(**'+repr(settings)+')'
        return jobs.submit(None,code,'Import authored motion: '+action,operation='animation')

    @new_session_tool()
    def create_session_from_motion_asset(job_id: str | None = None, engine: str = 'auto',
                                         motion_file: str | None = None,
                                         expected_sha256: str | None = None) -> dict:
        """Adopt a completed import as a new durable session with the measured rig,
        source mesh binding and editable clip. Source motion remains attributed.
        Choose exactly one job_id or motion_file. motion_file accepts the numeric
        animmcp-joint-motion/1 JSON interchange from an external motion generator;
        it verifies every measured joint sample against FK before adoption.
        See animmcp://docs/motion-authoring for the optional Kimodo converter.
        Next: solve_animation, render_preview, critique_motion, then edit poses,
        layer secondary motion, add contacts/cues, or assemble longer sequences."""
        data=motion_result(job_id,motion_file,expected_sha256)
        rig=RigProfile.load(data['rig'])
        plan=Plan.from_dict(data['plan'])
        S.lib._rigs[rig.name]=rig
        compile_plan(plan,S.lib)
        if engine not in ('auto','blender','fallback'):
            raise ValueError('engine must be auto, blender or fallback')
        S.rig_name,S.fps,S.plan=rig.name,plan.fps,plan
        S.engine_preference='fallback' if engine=='auto' and not rig.raw.get('mesh_source') and not rig.raw['parts'] else engine
        S.mark_dirty()
        return dict(rig=rig.name,joints=len(rig.joints),frames=len(plan.beats),fidelity=data['fidelity'],
                    mesh=rig.raw.get('mesh_source'),review='Visual and runtime review pending')

    @new_session_tool()
    def adopt_generated_motion(path: str, rig: str = 'r6_classic', fps: int = 60,
                               action: str | None = None, armature: str | None = None,
                               root_bone: str | None = None, source_forward: str = 'negative_y',
                               joint_map: dict | None = None, provenance: dict | None = None,
                               name: str | None = None, engine: str = '',
                               rigid_legs: str = 'grounded', rigid_arms: str = 'fold',
                               torso_twist: float = 0.5, travel: float | None = None,
                               leg_style: dict | None = None,
                               timeout_seconds: int = 180) -> dict:
        """One call from a humanoid clip file to an editable session on a Roblox rig.
        For motion made by a text-to-motion model, mocap or any downloaded clip:
        FBX, GLB/glTF, BVH, or animmcp-joint-motion JSON (Kimodo converter output).
        It imports the clip, recognises SMPL, SOMA, Mixamo and Unreal limb names,
        finds the floor the motion stands on, and retargets onto rig (r6_classic,
        r15_native, ...). Rigid R6 limbs follow shoulder-to-hand and hip-to-foot
        directions. rigid_legs='grounded' (default) then stands the clip on rigid
        legs: it reads from the source when each foot stands, gives a standing foot
        one spot on the floor and keeps it there (the leg aims at the spot, its
        heading holds while the body turns), draws the stance narrower than the
        performed one (a human stance copied by angle reads as the splits on legs
        with no knees), steps a foot the body turns or travels away from, and lets
        the pelvis height be what rigid legs give. The performed legs, pelvis and
        contacts are kept on the clip, so ground_legs can redo it with corrections
        and trim_animation / make_loop / retime_animation keep the feet planted.
        'stance' is the older rule (each frame on its own: a straight leg swings out
        when it would dig into the floor; feet slide and legs splay), 'endpoint' the
        plain hip-to-foot line. torso_twist (0..1, default 0.5): how much of the
        twist between hips and shoulders the rigid torso takes; a rigid torso is the
        pelvis too, and at 1 a boxer's shoulder turn swings both hips off their feet.
        travel: the most the pelvis may move over the floor, in studs (0 = in place);
        omit to keep the performed travel (trim_animation can limit it later).
        leg_style: see ground_legs. rigid_arms='fold' (default)
        points a straight arm along the upper arm while the source elbow is bent
        and along the hand once it straightens, so a guard hangs low, a wind-up
        pulls back and a punch reads as a thrust; 'endpoint' always follows the
        hand. The clip keeps one key per
        frame, so the whole performance is there to reshape:
        retime_animation turns realistic timing into snap-and-hold (compress the
        approach, repeat a source time to hold the contact), set_steps holds
        drawings, add_markers/add_hit_pause mark the hit, edit_poses or
        add_pose_layer change the acting, lock_feet/plant_feet_world pin contacts.
        action/armature/root_bone are only needed when the file has several; the
        error lists the choices. source_forward is the clip's facing after Blender
        import. name is the clip's name (default: the file name plus the rig).
        Pass provenance {source_page, author, license, prompt, seed}.
        Next: solve_animation, render_preview (mode 'mp4' needs the Blender engine),
        critique_motion. Review the result in motion before exporting."""
        from .retarget import retarget
        if type(fps) is not int or not 1 <= fps <= 240:
            raise ValueError('fps must be an integer from 1 to 240')
        target=S.lib.rig(rig)
        data,job_id=read_generated_motion(path,action=action,armature=armature,root_bone=root_bone,fps=fps,
                                          source_forward=source_forward,provenance=provenance,
                                          timeout_seconds=timeout_seconds)
        source=RigProfile.load(data['rig']);plan=Plan.from_dict(data['plan'])
        lib=Library();lib._rigs[source.name]=source
        prog=compile_plan(plan,lib)
        solver=FallbackEngine();solver.new_scene(source.raw,plan.fps);solver.solve(prog)
        rigid=any(len(c['joints'])==1 for c in target.chains.values())
        result=retarget(plan,solver.bake(),source,target,joint_map=joint_map,
                        ground_mode='prevent_penetration' if target.raw.get('parts') else 'none',
                        rigid_leg_strategy=rigid_legs if rigid else 'upper_segment',program=prog,
                        rigid_arm_strategy=rigid_arms if rigid else 'endpoint',source_ground='auto',name=name or _rig_name(Path(path))[4:]+'_'+target.name,
                        leg_style=leg_style,torso_twist=torso_twist if rigid and rigid_legs=='grounded' else 1.)
        grounding=result.metadata['retarget'].get('leg_grounding')
        if travel is not None and result.metadata.get('performance'):
            from . import leg_grounding
            poses=[dict(b.joint_quaternions) for b in result.beats if b.id.startswith('f')]
            out_poses,out_roots,grounding,kept=leg_grounding.reground(target,poses,result.metadata['performance'],travel=travel)
            for beat,pose,root in zip([b for b in result.beats if b.id.startswith('f')],out_poses,out_roots):
                beat.joint_quaternions=pose;beat.root_offset=list(root)
            result.metadata['performance']=kept;result.metadata['retarget']['leg_grounding']=grounding
        if provenance:
            result.metadata.setdefault('provenance',{}).update(provenance)
        compiled=compile_plan(result,S.lib)
        S.plan=None;S.program=None;S.bake=None;S.dirty=True
        S.rig_name,S.fps=rig,result.fps
        engine_name=S.ensure_engine(engine)
        S.plan=result;S.mark_dirty()
        adaptation=result.metadata['retarget']
        legs=None
        if grounding and grounding.get('grounded'):
            from .performance_tools import legs_text, plant_lines
            _,solved=S.ensure_solved()
            legs=dict(numbers=legs_text(target,solved,result.name),plants=plant_lines(grounding))
        return dict(name=result.name,rig=rig,engine=engine_name,fps=result.fps,frames=compiled.frames,legs=legs,
                    seconds=round((compiled.frames-1)/compiled.fps,3),
                    source=dict(rig=source.name,joints=len(source.joints),limb_naming=source.raw.get('limb_naming'),
                                import_job=job_id,fidelity=data.get('fidelity')),
                    joint_map=adaptation['joint_map'],floor=adaptation['source_ground'],
                    max_ground_lift=round(adaptation['max_ground_lift'],3),
                    limits=result.metadata['topology_limit'],
                    next="render_preview(views=['front','side','top']); trim_animation to the action; retime_animation "
                         "for snap-and-hold timing; make_loop for a walk, run or idle; ground_legs to correct the feet",
                    review='Visual and runtime review pending')

    @session_tool()
    def retarget_motion_asset(job_id: str | None = None, joint_map: dict | None = None,
                              root_scale: float | None = None, ground_mode: str = 'none',
                              torso_mode: str = 'landmarks',rigid_leg_strategy: str = 'upper_segment',
                              motion_file: str | None = None, expected_sha256: str | None = None,
                              effector_map: dict | None = None,
                              source_ground: str | float = 'auto',
                              rigid_arm_strategy: str = 'endpoint') -> dict:
        """Adapt a completed imported clip to this session's measured rig, including
        R6 and R15. Proposes mappings from declared humanoid chains; joint_map can
        override exact target->source names. Aligns measured rest directions so
        T-pose source arms do not stay sideways on an arms-down rig. R6 collapses
        bent limbs to an endpoint direction and reports that limitation.
        torso_mode='landmarks' fits the visible torso when spine articulation is
        reduced; a complete spine mapping preserves its source bone rotations.
        torso_mode='bone' and an explicit chest joint_map keep the mapped rotation.
        The returned torso_adaptation explains which policy was used.
        Measured hit effectors follow the destination joint mapping. effector_map
        overrides source hit selectors with existing destination joints/aliases;
        omitted or ambiguous measured effectors require an explicit mapping.
        Game-owned selectors unknown to the source rig remain unchanged and are
        listed in effector_adaptation.external_selectors for integration review.
        Choose exactly one job_id or motion_file (animmcp-joint-motion/1 JSON).
        File imports verify measured FK and optional expected_sha256 first.
        ground_mode='prevent_penetration' lifts measured part bounds above ground;
        this does not establish foot plants. Review contacts after retargeting.
        rigid_leg_strategy for rigs without knees: 'upper_segment' follows the
        thigh, 'endpoint' the hip-to-foot line, 'stance' is 'endpoint' plus a swing
        outward when the straight leg would dig into the floor (crouch, lunge,
        raised knee), so the pelvis keeps its height; needs ground_mode set.
        rigid_arm_strategy 'fold' follows the upper arm while the source elbow is
        bent and the hand once it straightens (punches read as thrusts on R6);
        'endpoint' (default) always follows the shoulder-to-hand line.
        source_ground says where the clip's floor is: 'auto' (default) notices a
        clip whose rest pose sits at the origin while the motion stands on a floor
        elsewhere (SMPL and many generator exports) and measures the floor from the
        motion; 'rest', 'motion' or a height in source units force the choice. The
        returned adaptation.source_ground reports what was used."""
        from .retarget import retarget
        data=motion_result(job_id,motion_file,expected_sha256)
        source=RigProfile.load(data['rig']);plan=Plan.from_dict(data['plan'])
        lib=Library();lib._rigs[source.name]=source
        prog=compile_plan(plan,lib)
        engine=FallbackEngine();engine.new_scene(source.raw,plan.fps);engine.solve(prog)
        result=retarget(plan,engine.bake(),source,S.lib.rig(S.rig_name),joint_map=joint_map,
                        root_scale=root_scale,ground_mode=ground_mode,torso_mode=torso_mode,
                        rigid_leg_strategy=rigid_leg_strategy,program=prog,effector_map=effector_map,
                        source_ground=source_ground,rigid_arm_strategy=rigid_arm_strategy)
        compiled = compile_plan(result,S.lib)
        S.plan=result;S.fps=result.fps;S.mark_dirty()
        return dict(name=result.name,frames=compiled.frames,adaptation=result.metadata['retarget'],
                    limits=result.metadata['topology_limit'],next='solve, inspect contacts, and review actual playback')
