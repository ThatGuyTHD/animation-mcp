"""Decode whole videos and preserve a same-camera sampled gesture comparison."""
import argparse
import json
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw
from verify_sequence_objects_protocol import read, write, binding


def main(args):
    report=read(args.render.resolve());out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    cases={};sheets=[]
    ids=[180,190,200,204,220,240,267,300,313,330,350,363]
    for row in report['cases']:
        result=row['result'];variant=row['variant'];videos={}
        for view,frames in result['render']['views'].items():
            assert len(frames)==result['video_frames']==364
            video=Path(row['blend']).parent/'playback'/(view+'.mp4')
            assert str(video) in result['render']['videos'] and video.is_file()
            probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
                '-count_frames','-show_entries','stream=width,height,avg_frame_rate,nb_read_frames,duration',
                '-of','json',str(video)],text=True))['streams'][0]
            assert int(probe['nb_read_frames'])==len(frames) and probe['avg_frame_rate']=='60/1'
            assert abs(float(probe['duration'])-364/60)<1e-6
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(video),'-f','null','-'],
                capture_output=True,text=True,check=True)
            assert not decoded.stderr.strip()
            videos[view]=dict(file=binding(video),probe=probe,full_decode_passed=True)
        cases[variant]=dict(videos=videos,seconds=(result['source_frames']-1)/result['source_fps'])
    rows={r['variant']:r for r in report['cases']}
    for view in ('left','front'):
        canvas=Image.new('RGB',(1536,1132),'#151922');draw=ImageDraw.Draw(canvas)
        for i,f in enumerate(ids):
            x=(i%3)*512;y=(i//3)*283
            for n,variant in enumerate(('baseline','authored')):
                path=rows[variant]['result']['render']['views'][view][f]
                with Image.open(path) as im:
                    # Same crop and scale in each cell; preserve the full frame.
                    canvas.paste(im.convert('RGB').resize((256,256)),(x+n*256,y+27))
                draw.text((x+n*256+5,y+6),f'{variant}  {f/60:.3f}s',fill='white')
        target=out/('comparison_'+view+'.png');canvas.save(target)
        sheets.append(dict(file=binding(target),view=view,frames=ids))
    write(out/'report.json',dict(status='verified_media',cases=cases,sheets=sheets,
        scope='Full video decode and identical original elapsed time. Same-camera sampled images support author inspection only; no continuous visual playback or artistic acceptance.'))
    print(json.dumps(dict(status='verified_media',videos=4,sheets=len(sheets))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--render',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);main(p.parse_args())
