"""Measure original skinned vertices across a whole roll and render both versions."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.library import RigProfile
from animation_mcp.motion_assets import imported_result
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_motion_retargeting import solve
from verify_sequence_objects_protocol import read, write, binding


CODE = '''import json, math
from pathlib import Path
import numpy as np
import bpy_ops
from animation_mcp.schemas import Program

settings = json.loads(Path(INPUT).read_text(encoding='utf-8'))
profile = settings['rig']
reference = {}
rows = {}
for label in ('source','before','after'):
    program = Program.from_dict(settings['programs'][label])
    assert not program.constraints and not program.locks and not program.pose_layers and not program.ik_tasks
    bpy_ops.new_scene(profile, program.fps)
    bpy_ops.solve(program.to_dict())
    names = bpy_ops.G['source_meshes']
    maxima = []
    count = 0
    for frame in range(program.frames):
        bpy.context.scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get()
        maximum = 0.
        for name in names:
            obj = bpy.data.objects[name].evaluated_get(deps)
            mesh = obj.to_mesh()
            try:
                vertices = np.array([tuple(obj.matrix_world @ v.co) for v in mesh.vertices])
                count += len(vertices)
                if label == 'source':
                    reference[(name,frame)] = vertices
                else:
                    assert vertices.shape == reference[(name,frame)].shape
                    maximum = max(maximum, float(np.linalg.norm(vertices-reference[(name,frame)],axis=1).max()))
            finally:
                obj.to_mesh_clear()
        maxima.append(maximum)
    rows[label] = dict(frames=program.frames, fps=program.fps, vertex_samples=count,
                       meshes=names, maximum_vertex_error=max(maxima), per_frame_maximum_error=maxima)
    bpy.ops.wm.save_as_mainfile(filepath=str(output_dir/(label+'.blend')))
    if label != 'source':
        rows[label]['render'] = render_views(str(output_dir/label/'playback'), subjects=names,
            environment_subjects=['Floor'], frames=list(range(program.frames)), views=['three_quarter'],
            size=512, video=True, fps=program.fps, forward_axis='positive_y', camera_elevation=.3)
assert rows['after']['maximum_vertex_error'] < .0001
assert rows['before']['maximum_vertex_error'] > .1
result = dict(status='passed', source_asset=profile['mesh_source'], cases=rows,
    scope='All original skinned vertices at every authored frame, plus complete offline MP4s. '
          'No new character geometry and no continuous artistic or native runtime acceptance.')
'''


def main(args):
    root = Path(__file__).resolve().parents[1]; out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    row = next(r for r in read(root/'exports/quality_upgrade/retarget_spine/before/report.json')['cases'] if r['label']=='Roll')
    data = imported_result(row['import_job_id']); rig = RigProfile.load(data['rig'])
    asset = rig.raw['mesh_source']; assert binding(Path(asset['path']))['sha256'] == asset['sha256']
    source = Plan.from_dict(data['plan']); program, bake = solve(source, rig)
    previous = root/'exports/quality_upgrade/retarget_spine/before/source_retarget.py'
    spec = importlib.util.spec_from_file_location('animation_mcp._retarget_skin_previous', previous)
    legacy = importlib.util.module_from_spec(spec); spec.loader.exec_module(legacy)
    plans = dict(source=source, before=legacy.retarget(source,bake,rig,rig,root_scale=1,program=program),
                 after=retarget(source,bake,rig,rig,root_scale=1,program=program))
    programs = {key:solve(plan, rig)[0].to_dict() for key, plan in plans.items()}
    inputs = out/'inputs.json'; write(inputs, dict(rig=rig.raw, programs=programs))
    for key, plan in plans.items():
        write(out/key/'plan.json', plan.to_dict())
    os.environ['ANIMMCP_JOB_DIR'] = str(out/'jobs')
    job = jobs.submit(None, CODE.replace('INPUT',repr(str(inputs))),
        'Compare retargeted roll on the original sourced skin at every frame',
        timeout_seconds=600, operation='animation')
    write(out/'submitted.json', job)
    print(json.dumps(dict(job_id=job['job_id'], status='started')), flush=True)
    while jobs.status(job['job_id'])['status']=='running':
        time.sleep(.5)
    terminal = jobs.status(job['job_id']); write(out/'terminal.json', terminal)
    assert terminal['status']=='complete' and terminal['exit_code']==0, terminal
    result = read(Path(terminal['result_file']))
    result.update(implementation_hash=IMPLEMENTATION_HASH, job_id=job['job_id'], source_import_job=row['import_job_id'])
    write(out/'report.json', result)
    print(json.dumps(dict(status=result['status'], before=result['cases']['before']['maximum_vertex_error'],
                          after=result['cases']['after']['maximum_vertex_error'])), flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
