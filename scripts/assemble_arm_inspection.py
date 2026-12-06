"""Assemble consecutive rendered frames for explicit offline self-inspection."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw


def main(args):
    args.output.mkdir(parents=True,exist_ok=False);sheets=[]
    for view in ('three_quarter','right'):
        frames=sorted((args.playback/view).glob('frame_*.png'))
        assert [int(p.stem.split('_')[-1]) for p in frames]==list(range(len(frames)))
        for start in range(0,len(frames),40):
            selected=frames[start:start+40];canvas=Image.new('RGB',(1792,1200),'#23252b');draw=ImageDraw.Draw(canvas)
            for i,path in enumerate(selected):
                x=(i%8)*224;y=(i//8)*240
                with Image.open(path) as picture:canvas.paste(picture.resize((224,224)),(x,y))
                draw.text((x+3,y+225),f'{view} {start+i}',fill='white')
            path=args.output/f'{view}_{start:03d}.png';canvas.save(path)
            sheets.append(dict(path=str(path.resolve()),view=view,first_frame=start,last_frame=start+len(selected)-1,
                frames=len(selected),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    (args.output/'frames.json').write_text(json.dumps(dict(sheets=sheets,total_frames=sum(s['frames'] for s in sheets),
        scope='Consecutive offline still frames, with inspection material overrides. Assembly alone is not visual acceptance.'),indent=2),encoding='utf-8')
    print(json.dumps([s['path'] for s in sheets]))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--playback',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
