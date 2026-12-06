"""Time-aligned full-body and original-pixel foot-detail comparison sheets."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8'));out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    requests=[(view,start,None) for view in ('front','right','three_quarter') for start in (152,168,184,200,216)]
    requests += [(view,start,(160,320,480,576)) for view in ('front','three_quarter') for start in (160,208)]
    sheets=[]
    for view,start,crop in requests:
        tile_height=200 if crop else 240
        canvas=Image.new('RGB',(1792,tile_height*4),'#20232a');draw=ImageDraw.Draw(canvas);windows=[]
        for row,label in enumerate(('baseline','fitted')):
            case=report['cases'][label];mapping={f:i for i,f in enumerate(case['result']['video_frame_indices'])}
            folder=Path(case['blend']).parent/'playback'/view
            for n,frame in enumerate(range(start,start+16)):
                x=(n%8)*224;y=(row*2+n//8)*tile_height
                with Image.open(folder/f'frame_{mapping[frame]:06d}.png') as source:
                    picture=source.crop(crop) if crop else source
                    height=179 if crop else 224
                    canvas.paste(picture.resize((224,height)),(x,y))
                draw.text((x+3,y+tile_height-15),f'{label} {frame/60:.3f}s',fill='white')
            windows.append(dict(label=label,view=view,first_preview_frame=start,last_preview_frame=start+15,
                start_time=start/60,end_time=(start+15)/60,frames=16,preview_fps=60,crop_original_pixels=crop))
        path=out/f'{view}_{start:04d}{"_feet" if crop else ""}.png';canvas.save(path)
        sheets.append(dict(path=str(path),windows=windows,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    result=dict(sheets=sheets,frame_instances=sum(w['frames'] for s in sheets for w in s['windows']),
        scope='Time-aligned consecutive offline frames, with explicitly recorded foot crops from original render pixels. Assembly alone does not establish inspection, real-time playback or artistic acceptance.')
    (out/'sheets.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(frame_instances=result['frame_instances'],sheets=len(sheets))),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--report',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
