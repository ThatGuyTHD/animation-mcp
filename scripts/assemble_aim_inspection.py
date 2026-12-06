"""Time-aligned original-pixel head crops, with separate full-body context."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from PIL import Image,ImageDraw
from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8'));out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    cases={(r['label'],r['variant']):r for r in report['cases']};sheets=[]
    windows_by_label={'lying':(args.lying_start,358),'cast':(232,375)}
    for label in args.labels:
        start,end=windows_by_label[label]
        sources={}
        for variant in ('baseline','aimed'):
            case=cases[label,variant];path=Path(case['result']['source'])
            sources[variant]=(case,json.loads((path/'bake.json').read_text(encoding='utf-8')),
                RigProfile.load(json.loads((path/'rig.json').read_text(encoding='utf-8'))))
        for view in ('right','three_quarter'):
            windows=[('context',[start,(start+end)//2,end],False)]
            windows += [(f'head_{f}',list(range(f,min(end+1,f+32))),True) for f in range(start,end+1,32)]
            for name,frames,crop in windows:
                columns=8 if crop else 3;tile=192 if crop else 384;rows=math.ceil(len(frames)/columns)
                canvas=Image.new('RGB',(columns*tile,(tile+20)*rows*2),'#20232a');draw=ImageDraw.Draw(canvas);entries=[]
                for v,variant in enumerate(('baseline','aimed')):
                    case,bake,rig=sources[variant];render=case['result']['render'];directory=Path(case['blend']).parent/'playback'/view
                    for n,frame in enumerate(frames):
                        image_path=directory/f'frame_{frame:06d}.png'
                        with Image.open(image_path) as im:
                            box=None
                            if crop:
                                f=frame/60*bake['fps'];a=min(bake['frames']-1,math.floor(f));b=min(a+1,bake['frames']-1);u=f-a
                                pose={j:K.qslerp(qs[a],qs[b],u) for j,qs in bake['local_quats'].items()}
                                wp,_=world_transforms(rig,pose,K.vlerp(bake['root_pos'][a],bake['root_pos'][b],u))
                                head=wp['Head'];blender_head=(head[0],-head[2],head[1])
                                center=render['tracking_centers'][str(frame)]
                                direction=K.vnorm((1,0,0) if view=='right' else (1,1,.20))
                                right=K.vnorm(K.vcross((0,0,1),direction));up=K.vcross(direction,right)
                                delta=K.vsub(blender_head,center);scale=512/render['camera_ortho_scale']
                                x=256+K.vdot(delta,right)*scale;y=256-K.vdot(delta,up)*scale
                                box=(round(x-64),round(y-64),round(x+64),round(y+64))
                                im=im.crop(box)
                            x=(n%columns)*tile;y=(v*rows+n//columns)*(tile+20)
                            canvas.paste(im.resize((tile,tile)),(x,y));draw.text((x+3,y+tile+2),f'{variant} {frame/60:.3f}s',fill='white')
                            entries.append(dict(variant=variant,frame=frame,time=frame/60,source=str(image_path),crop=box))
                path=out/f'{label}_{view}_{name}.png';canvas.save(path)
                sheets.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),label=label,view=view,
                    kind='consecutive_head_crops' if crop else 'sampled_body_context',frames=frames,entries=entries))
    result=dict(sheets=sheets,frame_instances=sum(len(s['entries']) for s in sheets),
        scope='Original render pixels. Camera metadata and measured head pivots locate crops. Assembly alone is not viewing, gameplay playback or independent acceptance.')
    (out/'sheets.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(sheets=len(sheets),frame_instances=result['frame_instances'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--report',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--labels',nargs='+',choices=['lying','cast'],default=['lying','cast'])
    p.add_argument('--lying-start',type=int,choices=range(359),default=180)
    main(p.parse_args())
