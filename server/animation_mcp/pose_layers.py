"""Sparse authored pose offsets over an existing solved performance."""
from __future__ import annotations
import copy
from dataclasses import asdict
import math
from .compiler import compile_plan
from . import easing as E
from .layer_blending import LayerSampler
from .schemas import Plan, Beat
from .timeline import carry_events, preserve_metadata


def offset_plan(name, rig, fps, duration, keys):
    if not isinstance(keys, list) or not 1 <= len(keys) <= 4096:
        raise ValueError('Provide sparse layer keys with time and joint offsets')
    delta=Plan(name=name+'_offsets',rig=rig,fps=fps)
    for i,key in enumerate(keys):
        if not isinstance(key, dict):
            raise ValueError('Layer keys must be objects')
        if set(key)-{'time','joints','joint_quaternions','root_offset','ease','hold'}:
            raise ValueError('Layer keys accept time, joints, joint_quaternions, root_offset, ease and hold')
        time,hold=key.get('time'),key.get('hold',0)
        if (type(time) not in (int,float) or not math.isfinite(time) or
                type(hold) not in (int,float) or not math.isfinite(hold) or hold<0 or
                not 0<=time<=duration or time+hold>duration+1e-9):
            raise ValueError('Layer times and holds must lie inside the base clip')
        delta.beats.append(Beat(id='offset_'+str(i),t=time,dur=0,
            joints=key.get('joints',{}),joint_quaternions=key.get('joint_quaternions',{}),
            root_offset=key.get('root_offset'),ease=key.get('ease','spline'),hold=hold))
    if max(b.t+b.hold for b in delta.beats)<duration:
        delta.beats.append(Beat('layer_end',t=duration,dur=0))
    return delta


def compile_layer(plan, fps, duration, layer, lib):
    if (not isinstance(layer, dict) or not {'id', 'keys'} <= set(layer) or
            set(layer)-{'id', 'keys', 'mode', 'weight', 'weight_keys', 'rotation_space', 'quiet_polish', 'still'} or
            not isinstance(layer.get('id'), str) or not layer['id'].strip()):
        raise ValueError('Each pose layer needs an id, keys and optional mode, weight, weight_keys, rotation_space, '
                         'quiet_polish')
    if 'quiet_polish' in layer and not isinstance(layer['quiet_polish'], bool):
        raise ValueError('Layer quiet_polish is true or false')
    mode, weight = layer.get('mode', 'additive'), layer.get('weight', 1.)
    rotation_space = layer.get('rotation_space', 'local')
    if rotation_space not in ('local', 'world'):
        raise ValueError('Layer rotation_space must be local or world')
    if mode not in ('additive', 'override'):
        raise ValueError('Layer mode must be additive or override')
    if type(weight) not in (int, float) or not math.isfinite(weight) or not 0 <= weight <= 1:
        raise ValueError('Layer weight must be finite and between zero and one')
    envelope = layer.get('weight_keys', [])
    if not isinstance(envelope, list) or len(envelope) > 4096:
        raise ValueError('Layer weight_keys must be a list of at most 4096 keys')
    compiled_weights = []; previous = -1.
    weight_eases = set(E.names()) - {'back_in', 'back_out', 'elastic_out'}
    for key in envelope:
        if (not isinstance(key, dict) or not {'time', 'weight'} <= set(key) or
                set(key)-{'time', 'weight', 'ease'}):
            raise ValueError('Layer weight keys accept time, weight and optional ease')
        time, value, ease = key['time'], key['weight'], key.get('ease', 'spline')
        if (type(time) not in (int, float) or not math.isfinite(time) or not previous < time <= duration or
                time < 0 or type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1):
            raise ValueError('Layer weight times must increase inside the clip; weights must be finite in [0,1]')
        if not isinstance(ease, str) or ease not in weight_eases:
            raise ValueError('Layer weights require non-overshooting easing, such as linear or spline')
        previous = time
        compiled_weights.append((time * fps, (value, 0., 0.), ease, 0.))
    delta = offset_plan(plan.name, plan.rig, fps, duration, layer['keys'])
    compiled = compile_plan(delta, lib)
    keys = [asdict(k) for k in compiled.fk_keys]
    if mode == 'override' or rotation_space == 'world':
        # The offset compiler seeds every joint and root with identity. Those
        # synthetic defaults are not authored replacement/world channels.
        joints = {j for key in layer['keys'] for field in ('joints', 'joint_quaternions') for j in key.get(field, {})}
        root_authored = any(key.get('root_offset') is not None for key in layer['keys'])
        masked = []
        for key in keys:
            if key['joint'] not in joints: key['quat'] = None
            if not root_authored: key['pos'] = None
            if key['quat'] is not None or key['pos'] is not None: masked.append(key)
        keys = masked
    if layer.get('still'):
        keys = _still(keys, layer['still'])
    result = dict(id=layer['id'], fk_keys=keys, mode=mode, weight=weight, weight_keys=compiled_weights)
    if 'rotation_space' in layer:
        result['rotation_space'] = rotation_space
    if layer.get('quiet_polish'):
        result['quiet_polish'] = True
    return result


def compile_pose_layers(plan, program, lib):
    if not isinstance(plan.pose_layers,list) or len(plan.pose_layers)>32:
        raise ValueError('pose_layers must contain at most 32 ordered layers')
    result=[];seen=set()
    for layer in plan.pose_layers:
        if (not isinstance(layer,dict) or
                not isinstance(layer.get('id'),str) or not layer['id'].strip() or
                layer['id'] in seen):
            raise ValueError('Each pose layer needs a unique nonempty id and keys')
        seen.add(layer['id'])
        result.append(compile_layer(plan, program.fps, (program.frames-1)/program.fps, layer, lib))
    return result


def edit_contact_layer(plan, keys, lib, layer_id=None, *, mode=None, weight=None, weight_keys=None,
                       rotation_space=None):
    """Keep original timing and contact controls; replace one sparse layer by id."""
    result=Plan.from_dict(plan.to_dict())
    if not isinstance(result.pose_layers,list):
        raise ValueError('pose_layers must be an ordered list')
    if layer_id is not None and (not isinstance(layer_id,str) or not layer_id.strip()):
        raise ValueError('layer_id must be a nonempty string')
    if layer_id is None:
        used={row.get('id') for row in result.pose_layers if isinstance(row,dict)}
        index=1
        while f'layer_{index}' in used:index+=1
        layer_id=f'layer_{index}'
    found=[i for i,row in enumerate(result.pose_layers) if isinstance(row,dict) and row.get('id')==layer_id]
    if len(found)>1:raise ValueError('Pose layer ids must be unique')
    if keys==[]:
        if not found:raise ValueError('An empty key list removes an existing layer_id')
        if any(value is not None for value in (mode, weight, weight_keys, rotation_space)):
            raise ValueError('Removing a layer does not accept blend settings')
        result.pose_layers.pop(found[0])
    else:
        row=copy.deepcopy(result.pose_layers[found[0]]) if found else dict(id=layer_id)
        row['keys']=copy.deepcopy(keys)
        for name,value in [('mode',mode),('weight',weight),('weight_keys',weight_keys),('rotation_space',rotation_space)]:
            if value is not None:row[name]=copy.deepcopy(value)
        if found:result.pose_layers[found[0]]=row
        else:result.pose_layers.append(row)
    compile_plan(result,lib)  # Validate the complete edit before committing it.
    return result,layer_id


def apply_pose_layer(plan, program, bake, keys, lib, *, mode=None, weight=None, weight_keys=None,
                     rotation_space=None):
    layer=dict(id='baked_layer',keys=keys)
    for name,value in [('mode',mode),('weight',weight),('weight_keys',weight_keys),('rotation_space',rotation_space)]:
        if value is not None:layer[name]=copy.deepcopy(value)
    compiled=compile_layer(plan,bake.fps,(bake.frames-1)/bake.fps,layer,lib)
    sampler=LayerSampler(compiled,lib.rig(plan.rig))
    result=Plan(name=plan.name,rig=plan.rig,fps=bake.fps,loop=plan.loop,priority=plan.priority,
                intent=plan.intent,export_target=plan.export_target)
    for f in range(bake.frames):
        pose={j:bake.local_quats[j][f] for j in bake.joints}
        root=sampler.apply(f,pose,bake.root_pos[f])
        result.beats.append(Beat(id=f'f{f}',t=f/bake.fps,dur=0,ease='linear',
            joint_quaternions={j:list(q) for j,q in pose.items()},root_offset=list(root)))
    carry_events(result, program)
    result.gameplay_root_keys=[dict(time=f/program.fps,position=list(p)) for f,p in program.gameplay_root]
    result.objects=copy.deepcopy(plan.objects)
    result.metadata=preserve_metadata(plan,layer_source=plan.to_dict(),pose_layer=copy.deepcopy(keys),
        pose_layer_blend={k:copy.deepcopy(v) for k,v in layer.items() if k not in ('keys','id')},
        contact_review='Constraints were baked before layering; reapply and review affected contacts',
        provenance=copy.deepcopy(plan.metadata.get('provenance',{})))
    return result


def register(mcp,registry,S,session_tool,export_root):
    @session_tool()
    def add_pose_layer(keys: list[dict], stage: str = 'baked', layer_id: str | None = None,
                       mode: str | None = None, weight: float | None = None,
                       weight_keys: list[dict] | None = None,
                       rotation_space: str | None = None) -> dict:
        """Shape a sourced or original performance with sparse authored pose layers.
        keys: [{time:0,joints:{Head:[0,0,0]}},
               {time:1,joints:{Head:[0,25,0]},ease:'spline'},
               {time:2,joints:{Head:[0,0,0]}}]. Offsets compose in each joint's
        local canonical axes; root_offset adds canonical world displacement
        (it does not rotate with the character's current heading).
        Unnamed joints, base timing, markers, objects and gameplay root survive.
        An offset persists until changed: return it to zero for a temporary layer.
        Useful for acting, charge escalation, silhouette, recoil and recovery.
        Default mode='additive' composes local offsets. mode='override' blends
        toward absolute local canonical joint rotations and absolute visual-root
        offsets, replacing ONLY explicitly authored channels. Omitted joints/root
        survive. weight in [0,1] multiplies weight_keys [{time:0,weight:0},
        {time:.5,weight:1,ease:'spline'},{time:1,weight:0}]. Weight keys use seconds,
        increasing times and non-overshooting easing. First/last weights persist
        outside their keys, so explicitly author zero for unaffected spans.
        Named replacement preserves omitted blend settings; weight_keys=[] clears
        its envelope. New layers default to additive, weight=1, no envelope.
        rotation_space='world' interprets rotations in canonical world axes:
        additive turns the incoming world orientation around those fixed axes;
        override blends toward an absolute world orientation. The solver converts
        to local channels using each frame's updated parent pose, parent first.
        Unnamed descendants inherit parent movement. Explicit additive offsets on
        both parent and child accumulate; world override avoids inheriting a
        second parent turn at full weight. This rotates about each joint pivot,
        not the scene origin; root translation keeps its existing world semantics.
        Default rotation_space='local' keeps existing local-axis behavior. Named
        edits preserve omitted rotation_space. Contacts/aim still solve afterward.
        stage='before_contacts' keeps sparse editable layers, original beats,
        IK, foot locks and object contacts. Offsets run before their solve;
        contact fades run exactly once. layer_id creates/replaces a named layer
        in order; keys=[] removes that id. Key seconds include existing holds.
        Default stage='baked' offsets the solved pose and bakes contact controls
        into source metadata. Recheck actual skin, reach and playback either way."""
        if stage not in ('baked','before_contacts'):
            raise ValueError("stage must be 'baked' or 'before_contacts'")
        if stage=='before_contacts':
            result,identifier=edit_contact_layer(S.require_plan(),keys,S.lib,layer_id,
                mode=mode,weight=weight,weight_keys=weight_keys,rotation_space=rotation_space)
            S.plan=result;S.mark_dirty()
            return dict(stage=stage,layer_id=identifier,layer_keys=len(keys),layers=len(result.pose_layers),
                constraints=len(result.constraints),foot_locks=len(result.foot_locks),
                next='Solve and inspect actual contacts, reach and continuous playback')
        if layer_id is not None:raise ValueError(
            "layer_id names a layer that stays editable, which stage='before_contacts' keeps. The default "
            "stage='baked' folds this call's offsets into the solved poses and keeps no layer to name: "
            "leave layer_id out, or pass stage='before_contacts' to create or replace that layer")
        plan=S.require_plan();program,bake=S.ensure_solved()
        result=apply_pose_layer(plan,program,bake,keys,S.lib,mode=mode,weight=weight,weight_keys=weight_keys,
            rotation_space=rotation_space)
        compile_plan(result,S.lib)
        S.plan=result;S.mark_dirty()
        return dict(frames=bake.frames,layer_keys=len(keys),next='Review poses, contacts and continuous playback')


def _still(keys, windows):
    """Still windows (set_polish(still=...)): inside [start, end] a joint keeps the layer value it had at
    start, then blends back to the layer over `blend` frames. Used on the pinned polish layer so a span
    the author holds does not drift with springs, and nothing outside it changes."""
    from . import kinematics as K
    if not isinstance(windows, list) or any(
                        set(w) - {'start', 'end', 'joints', 'blend', 'hold'} or w.get('hold', 'start') not in ('start', 'end')
            or type(w.get('start')) is not int or type(w.get('end')) is not int or w['end'] < w['start']
            or type(w.get('blend', 3)) is not int or w.get('blend', 3) < 0 for w in windows):
        raise ValueError('Layer still windows are {start, end, joints?, blend?} in whole frames')
    by_joint = {}
    for key in keys:
        if key.get('quat') is not None:
            by_joint.setdefault(key['joint'], {})[key['frame']] = key
    for w in windows:
        for joint, frames in by_joint.items():
            anchor = w['start'] if w.get('hold', 'start') == 'start' else w['end']
            if w.get('joints') and joint not in w['joints'] or anchor not in frames:
                continue
            held = tuple(frames[anchor]['quat'])
            blend = w.get('blend', 3)
            for fr, key in frames.items():
                if w['start'] <= fr <= w['end']:
                    key['quat'] = held
                elif w['end'] < fr < w['end'] + blend:
                    key['quat'] = K.qslerp(held, tuple(key['quat']), (fr - w['end']) / blend)
    return keys
