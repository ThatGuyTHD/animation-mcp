"""Time-aligned comparisons of landing and cast performance frames."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8'));out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    indices=report['cases']['fitted']['result']['video_frame_indices']
    if args.draft:
        windows=[('landing',[i for i in indices if i<280]),('cast',[i for i in indices if i>=280])]
    else:
        windows=[(f'landing_{start}',list(range(start,start+16))) for start in (184,200,216)]
        windows += [(f'cast_{start}',list(range(start,start+16))) for start in (280,296,312,328,344,360)]
    sheets=[]
    for view in ('front','right','three_quarter'):
        for name,frames in windows:
            rows=(len(frames)+7)//8;canvas=Image.new('RGB',(1792,240*rows*2),'#20232a');draw=ImageDraw.Draw(canvas)
            entries=[]
            for c,label in enumerate(('baseline','fitted')):
                case=report['cases'][label];mapping={f:i for i,f in enumerate(case['result']['video_frame_indices'])}
                directory=Path(case['blend']).parent/'playback'/view
                for n,frame in enumerate(frames):
                    x=(n%8)*224;y=(c*rows+n//8)*240
                    with Image.open(directory/f'frame_{mapping[frame]:06d}.png') as im:canvas.paste(im.resize((224,224)),(x,y))
                    draw.text((x+3,y+225),f'{label} {frame/60:.3f}s',fill='white')
                entries.append(dict(label=label,view=view,frames=frames,times=[f/60 for f in frames],consecutive=not args.draft))
            path=out/f'{view}_{name}.png';canvas.save(path)
            sheets.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),windows=entries))
    result=dict(sheets=sheets,frame_instances=sum(len(w['frames']) for s in sheets for w in s['windows']),
        scope='Assembly of original render pixels for local inspection; assembly is not evidence of viewing, real-time playback or independent artistic acceptance.')
    (out/'sheets.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(sheets=len(sheets),frame_instances=result['frame_instances'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--report',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--draft',action='store_true');main(p.parse_args())
