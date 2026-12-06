"""Consecutive comparison and complete ending windows for the stopping study."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8'));args.output.mkdir(parents=True,exist_ok=False);sheets=[]
    def assemble(view,windows,name):
        columns=8;rows=sum((len(frames)+7)//8 for _,frames in windows)
        canvas=Image.new('RGB',(1792,rows*240),'#20232a');draw=ImageDraw.Draw(canvas);offset=0;record=[]
        for label,frames in windows:
            case=report['cases'][label];mapping={f:i for i,f in enumerate(case['result']['rendered_frames'])}
            folder=Path(case['blend']).parent/'playback'/view
            for i,frame in enumerate(frames):
                x=(i%columns)*224;y=(offset+i//columns)*240
                path=folder/f'frame_{mapping[frame]:06d}.png'
                with Image.open(path) as picture:canvas.paste(picture.resize((224,224)),(x,y))
                draw.text((x+4,y+225),f'{label} {view} f{frame}',fill='white')
            offset+=(len(frames)+7)//8;record.append(dict(label=label,view=view,first=frames[0],last=frames[-1],frames=len(frames)))
        path=args.output/name;canvas.save(path)
        sheets.append(dict(path=str(path.resolve()),windows=record,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    for view in ('three_quarter','right','front'):
        for start in (152,168,184,200):assemble(view,[(label,list(range(start,start+16))) for label in ('baseline','stopped')],f'{view}_{start:04d}.png')
    for view in ('right','front'):
        for start,end in ((320,360),(360,376)):assemble(view,[('stopped',list(range(start,end)))],f'stopped_{view}_tail_{start:04d}.png')
    result=dict(sheets=sheets,frame_instances=sum(w['frames'] for s in sheets for w in s['windows']),
        scope='Selected consecutive offline windows at original animation frame numbers. The new stop has different timing; montage assembly does not prove inspection.')
    (args.output/'sheets.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(frame_instances=result['frame_instances'],sheets=[s['path'] for s in sheets])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--report',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
