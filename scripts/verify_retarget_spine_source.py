"""Check the saved skin playback against the actual original GLB animation."""
import argparse
import json
import os
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


CODE = '''import json, math
from pathlib import Path
import numpy as np
from mathutils import Matrix
from motion_assets import catalog, select_action, skin_meshes, conversion

settings = json.loads(Path(INPUT).read_text(encoding='utf-8'))
source = settings['source']
info = catalog(source['path'])
assert info['sha256'] == source['sha256']
arm = bpy.data.objects[source['armature']]
action = bpy.data.actions[settings['action']]
select_action(arm, action)
start, end = action.frame_range
bridge = Matrix(((1,0,0,0),(0,0,-1,0),(0,1,0,0),(0,0,0,1)))
C = bridge @ conversion(source['units_scale'], source['source_forward'])
names = [m.name for m in skin_meshes(arm, bpy.context.scene.objects)]
reference = {}
frames = settings['frames']
for frame in range(frames):
    t = start + frame/(frames-1)*(end-start)
    bpy.context.scene.frame_set(math.floor(t), subframe=t%1)
    deps = bpy.context.evaluated_depsgraph_get()
    for name in names:
        obj = bpy.data.objects[name].evaluated_get(deps); mesh = obj.to_mesh()
        try:
            reference[(name,frame)] = np.array([tuple(C @ obj.matrix_world @ v.co) for v in mesh.vertices])
        finally:
            obj.to_mesh_clear()
rows = {}
for label, path in settings['blends'].items():
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    maxima = []; count = 0
    for frame in range(frames):
        bpy.context.scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get(); maximum = 0.
        for name in names:
            obj = bpy.data.objects[name].evaluated_get(deps); mesh = obj.to_mesh()
            try:
                vertices = np.array([tuple(obj.matrix_world @ v.co) for v in mesh.vertices])
                assert vertices.shape == reference[(name,frame)].shape
                count += len(vertices)
                maximum = max(maximum, float(np.linalg.norm(vertices-reference[(name,frame)],axis=1).max()))
            finally:
                obj.to_mesh_clear()
        maxima.append(maximum)
    rows[label] = dict(maximum_vertex_error=max(maxima), vertex_samples=count,
                      per_frame_maximum_error=maxima)
assert rows['source']['maximum_vertex_error'] < .0001
assert rows['after']['maximum_vertex_error'] < .0001
assert rows['before']['maximum_vertex_error'] > .1
result = dict(status='passed', source_asset=source, source_action=settings['action'],
    source_frame_range=[start,end], sampled_frames=frames, cases=rows,
    scope='Every original GLB skinned vertex at matching authored source times versus saved Blender playbacks. '
          'Numerical import/retarget/render fidelity, not artistic or native runtime acceptance.')
'''


def main(args):
    root=Path(__file__).resolve().parents[1]; out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    previous=root/'exports/quality_upgrade/retarget_spine/skin_r1'
    report=read(previous/'report.json'); terminal=read(previous/'terminal.json')
    directory=Path(terminal['output_directory']); source=report['source_asset']
    assert binding(Path(source['path']))['sha256']==source['sha256']
    paths={name:str(directory/(name+'.blend')) for name in ('source','before','after')}
    for path in paths.values():
        receipt=next(a for a in terminal['artifacts'] if a['path']==path)
        assert binding(Path(path))['sha256']==receipt['sha256']
    inputs=out/'inputs.json';write(inputs,dict(source=source,action='Roll',frames=89,blends=paths))
    os.environ['ANIMMCP_JOB_DIR']=str(out/'jobs')
    job=jobs.submit(None,CODE.replace('INPUT',repr(str(inputs))),
        'Verify all roll skin vertices against the original authored GLB',operation='inspection',timeout_seconds=180)
    write(out/'submitted.json',job);print(json.dumps(dict(job_id=job['job_id'],status='started')),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    result=jobs.status(job['job_id']);write(out/'terminal.json',result)
    assert result['status']=='complete' and result['exit_code']==0,result
    data=read(Path(result['result_file']));data['implementation_hash']=IMPLEMENTATION_HASH
    write(out/'report.json',data)
    print(json.dumps({k:v['maximum_vertex_error'] for k,v in data['cases'].items()}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
