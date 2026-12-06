"""Consecutive original-pixel body comparisons for the authored recovery."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8'));out=args.output.resolve()
    cases={c['variant']:c for c in report['cases']};sheets=[]
    assert {'baseline','fitted'} <= set(cases)
    fps=cases['baseline']['result']['video_fps']
    assert fps==cases['fitted']['result']['video_fps']
    assert 0<=args.start_frame<=args.end_frame<min(cases[v]['result']['video_frames'] for v in ('baseline','fitted'))
    out.mkdir(parents=True,exist_ok=False)
    for view in args.views:
        for start in range(args.start_frame,args.end_frame+1,8):
            frames=list(range(start,min(start+8,args.end_frame+1)));columns=4;tile=384;rows=2
            canvas=Image.new('RGB',(columns*tile,2*rows*(tile+20)),'#20232a');draw=ImageDraw.Draw(canvas);entries=[]
            for variant_index,variant in enumerate(('baseline','fitted')):
                folder=Path(cases[variant]['blend']).parent/'playback'/view
                for n,frame in enumerate(frames):
                    path=folder/f'frame_{frame:06d}.png';x=(n%columns)*tile;y=(variant_index*rows+n//columns)*(tile+20)
                    with Image.open(path) as im:canvas.paste(im.resize((tile,tile)),(x,y))
                    draw.text((x+4,y+tile+3),f'{variant} {frame/fps:.3f}s',fill='white')
                    entries.append(dict(variant=variant,frame=frame,time=frame/fps,source=str(path)))
            path=out/f'{view}_{start:04d}.png';canvas.save(path)
            sheets.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),view=view,frames=frames,entries=entries))
    report=dict(sheets=sheets,frame_instances=sum(len(s['entries']) for s in sheets),fps=fps,
        frame_range=[args.start_frame,args.end_frame],views=args.views,
        scope='Every consecutive preview frame in the stated range and views for both variants. Original pixels resized uniformly without pose edits. Each render camera follows its own body bounds. Assembly is not viewing or artistic acceptance.')
    (out/'sheets.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(sheets=len(sheets),frame_instances=report['frame_instances'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--report',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--start-frame',type=int,default=306);p.add_argument('--end-frame',type=int,default=375)
    p.add_argument('--views',nargs='+',choices=['front','rear','left','right','top','three_quarter'],default=['left','rear','three_quarter'])
    main(p.parse_args())
