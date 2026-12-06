"""Measure original thigh triangles against the sourced bench's actual horizontal top faces."""
import argparse
import json
from pathlib import Path
import struct

from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile


def top_faces(scene):
    raw=Path(scene['asset']).read_bytes();assert raw[:4]==b'glTF'
    cursor=12;meta=None;binary=None
    while cursor<len(raw):
        count,kind=struct.unpack_from('<II',raw,cursor);chunk=raw[cursor+8:cursor+8+count];cursor+=8+count
        if kind==0x4e4f534a:meta=json.loads(chunk)
        elif kind==0x004e4942:binary=chunk
    def accessor(index):
        a=meta['accessors'][index];v=meta['bufferViews'][a['bufferView']]
        codes={5121:'B',5123:'H',5125:'I',5126:'f'};n={'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4}[a['type']]
        fmt='<'+codes[a['componentType']]*n;size=struct.calcsize(fmt);step=v.get('byteStride',size)
        start=v.get('byteOffset',0)+a.get('byteOffset',0)
        return [struct.unpack_from(fmt,binary,start+i*step) for i in range(a['count'])]
    result=[]
    for node in meta.get('nodes',[]):
        if 'mesh' not in node:continue
        assert node.get('translation',[0,0,0])==[0,0,0] and node.get('scale',[1,1,1])==[1,1,1]
        assert node.get('rotation',[0,0,0,1])==[0,0,0,1] and 'matrix' not in node
        for primitive in meta['meshes'][node['mesh']]['primitives']:
            assert primitive.get('mode',4)==4
            vertices=[K.vadd(K.vscale(v,scene['scale']),scene['translation']) for v in accessor(primitive['attributes']['POSITION'])]
            indices=[r[0] for r in accessor(primitive['indices'])]
            for start in range(0,len(indices),3):
                triangle=[vertices[i] for i in indices[start:start+3]]
                if all(abs(v[1]-scene['seat_y'])<1e-6 for v in triangle):result.append(triangle)
    assert result, 'No measured horizontal top faces found'
    return result


def cross(a,b,c):
    return (b[0]-a[0])*(c[2]-a[2])-(b[2]-a[2])*(c[0]-a[0])


def clip(triangle,top):
    """Clip a 3D surface triangle to a convex XZ footprint, retaining interpolated Y."""
    sign=1 if cross(*top)>0 else -1
    points=triangle
    for a,b in zip(top,top[1:]+top[:1]):
        output=[]
        if not points:break
        for first,last in zip(points,points[1:]+points[:1]):
            d1,d2=sign*cross(a,b,first),sign*cross(a,b,last)
            inside1,inside2=d1>=-1e-10,d2>=-1e-10
            if inside1:output.append(first)
            if inside1!=inside2:
                t=d1/(d1-d2);output.append(K.vlerp(first,last,t))
        points=output
    return points


def main(args):
    scene=json.loads(args.scene.read_text(encoding='utf-8'));top=top_faces(scene)
    bake=json.loads((args.candidate/'bake.json').read_text(encoding='utf-8'))
    rig=RigProfile.load(json.loads((args.candidate/'rig.json').read_text(encoding='utf-8')))
    surfaces={}
    for j in ('LeftUpperLeg','RightUpperLeg'):
        data=json.loads((args.surfaces/(j+'.json')).read_text(encoding='utf-8'));part=rig.raw['parts'][j]
        rest=part['rest_cframe'];q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]])
        vertices=[K.vadd(K.vsub(part['center'],rig.pivot(j)),K.qrot(q,v)) for v in data['vertices']]
        surfaces[j]=(vertices,[f['vertices'] for f in data['faces']])
    rows=[]
    for step in range((bake['frames']-1)*4+1):
        f,u=divmod(step,4);u/=4;n=min(bake['frames']-1,f+1)
        pose={j:K.qslerp(bake['local_quats'][j][f],bake['local_quats'][j][n],u) for j in rig.joints}
        wp,wq=world_transforms(rig,pose,K.vlerp(bake['root_pos'][f],bake['root_pos'][n],u))
        row=dict(frame=f+u,parts={})
        for j,(vertices,faces) in surfaces.items():
            world=[K.vadd(wp[j],K.qrot(wq[j],v)) for v in vertices];low=None
            for face in faces:
                triangle=[world[i] for i in face]
                for top_face in top:
                    polygon=clip(triangle,top_face)
                    if polygon:
                        candidate=min(polygon,key=lambda v:v[1])
                        if low is None or candidate[1]<low[1]:low=candidate
            row['parts'][j]=dict(minimum_y=low[1],point=low,clearance=low[1]-scene['seat_y']) if low else None
        rows.append(row)
    measures=[dict(frame=r['frame'],part=j,**v) for r in rows for j,v in r['parts'].items() if v]
    report=dict(top_face_count=len(top),worst=min(measures,key=lambda r:r['clearance']),final=rows[-1],samples=rows,
        scope='Original thigh triangles clipped to the actual horizontal cushion top faces at quarter-frame intervals; excludes bench sides, legs and other body contacts.')
    output=args.candidate/'bench_support.json'
    assert not output.exists(),'Preserve previous measurements'
    output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('top_face_count','worst','final')},indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--candidate',type=Path,required=True);p.add_argument('--scene',type=Path,required=True)
    p.add_argument('--surfaces',type=Path,default=Path('C:/AI/Local-3D-Models/Roblox-Native-R15/snapshot-20260913-r2'))
    main(p.parse_args())
