"""Assemble time-aligned original-skin support comparison windows."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image,ImageDraw


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8'));out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    sheets=[]
    for view in ('front','right','three_quarter'):
        for start in (152,168,184,200,216):
            labels=('baseline','fitted') if start<216 else ('fitted',)
            canvas=Image.new('RGB',(1792,480*len(labels)),'#20232a');draw=ImageDraw.Draw(canvas);windows=[]
            for row,label in enumerate(labels):
                case=report['cases'][label];mapping={f:i for i,f in enumerate(case['result']['video_frame_indices'])}
                folder=Path(case['blend']).parent/'playback'/view
                for n,frame in enumerate(range(start,start+16)):
                    x=(n%8)*224;y=(row*2+n//8)*240
                    path=folder/f'frame_{mapping[frame]:06d}.png'
                    with Image.open(path) as picture:canvas.paste(picture.resize((224,224)),(x,y))
                    draw.text((x+3,y+225),f'{label} {frame/60:.3f}s',fill='white')
                windows.append(dict(label=label,view=view,first_preview_frame=start,last_preview_frame=start+15,
                    start_time=start/60,end_time=(start+15)/60,frames=16,preview_fps=60))
            path=out/f'{view}_{start:04d}.png';canvas.save(path)
            sheets.append(dict(path=str(path),windows=windows,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    result=dict(sheets=sheets,frame_instances=sum(w['frames'] for s in sheets for w in s['windows']),
        scope='Consecutive 60 FPS time-aligned preview samples; original fitted source is 120 FPS. Montage assembly does not establish inspection or artistic acceptance.')
    (out/'sheets.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(frame_instances=result['frame_instances'],sheets=[s['path'] for s in sheets])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--report',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
