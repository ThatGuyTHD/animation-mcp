"""Inspect non-adjacent arm/body intersections on original captured native meshes."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs

CODE=r'''
from mathutils.bvhtree import BVHTree
from mathutils import Vector
names=['LeftHand','RightHand','LeftLowerArm','RightLowerArm','LeftUpperArm','RightUpperArm',
       'UpperTorso','LowerTorso','LeftUpperLeg','RightUpperLeg']
pairs=[]
for side,other in [('Left','Right'),('Right','Left')]:
    for part in ['Hand','LowerArm']:
        a=side+part
        for b in ['UpperTorso','LowerTorso',side+'UpperLeg',other+'UpperLeg',other+'LowerArm',other+'Hand']:
            pair=tuple(sorted((a,b)))
            if pair not in pairs:pairs.append(pair)
objects={name:bpy.data.objects[name+'_box'] for name in names}
assert all(obj.get('mesh_source') for obj in objects.values()),'Use existing captured body surfaces'
reports={pair:dict(parts=pair,intersection_frames=[],inside_vertex_frames=[],max_depth=0.,worst_frame=None) for pair in pairs}
for frame in range(bpy.context.scene.frame_start,bpy.context.scene.frame_end+1):
    bpy.context.scene.frame_set(frame)
    verts={name:[obj.matrix_world@v.co for v in obj.data.vertices] for name,obj in objects.items()}
    trees={name:BVHTree.FromPolygons(verts[name],[list(p.vertices) for p in obj.data.polygons],all_triangles=True)
           for name,obj in objects.items()}
    for pair in pairs:
        a,b=pair;row=reports[pair]
        intersections=trees[a].overlap(trees[b])
        if intersections:row['intersection_frames'].append(frame)
        depth=0.
        for first,second in ((a,b),(b,a)):
            for point in verts[first]:
                closest,normal,index,distance=trees[second].find_nearest(point)
                if closest is not None and (point-closest).dot(normal)<-1e-6:
                    depth=max(depth,distance)
        if depth>.001:row['inside_vertex_frames'].append(frame)
        if depth>row['max_depth']:row['max_depth']=depth;row['worst_frame']=frame
result=dict(rows=sorted(reports.values(),key=lambda row:row['max_depth'],reverse=True),
    frames=bpy.context.scene.frame_end-bpy.context.scene.frame_start+1,
    scope='Original rigid mesh triangle intersections and nearest oriented surface depth at authored frames. Depth samples vertices; it is not an exact intersection-volume metric. Parent/child seams excluded, hand/thigh contacts retained for inspection.')
'''

def main(args):
    args.output.mkdir(parents=True,exist_ok=False)
    job=jobs.submit(str(args.blend.resolve()),CODE,'Measure actual non-adjacent arm and body surface overlaps',operation='inspection')
    (args.output/'pending.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    print(json.dumps(dict(job_id=job['job_id'],status=job['status'])),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(1)
    status=jobs.status(job['job_id']);assert status['status']=='complete',status
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    report=dict(job_id=job['job_id'],source=str(args.blend.resolve()),result=result)
    (args.output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps([dict(parts=r['parts'],max_depth=r['max_depth'],frame=r['worst_frame'],
        intersection_frames=len(r['intersection_frames']),inside_frames=len(r['inside_vertex_frames'])) for r in result['rows']],indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--blend',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
