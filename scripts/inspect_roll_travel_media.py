"""Decode complete travel videos and preserve fixed-camera source-time samples."""
import argparse
import json
from pathlib import Path
import subprocess
from PIL import Image,ImageDraw
from verify_sequence_objects_protocol import read,write,binding


def main(args):
    report=read(args.render.resolve());out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    result=report['result'];assert result['video_frames']==481 and result['source_frames']==961
    frames=[0,228,235,240,244,248,252,256,260,264,268,272,276,278,280,290,305,320,400,480]
    videos={};sheets=[]
    for view,images in result['render']['views'].items():
        assert len(images)==481
        video=Path(report['blend']).parent/'playback'/(view+'.mp4')
        assert str(video) in result['render']['videos']
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
            '-show_entries','stream=width,height,avg_frame_rate,nb_read_frames,duration','-of','json',str(video)],text=True))['streams'][0]
        assert probe['avg_frame_rate']=='60/1' and probe['nb_read_frames']=='481'
        assert abs(float(probe['duration'])-481/60)<1e-6
        decoded=subprocess.run(['ffmpeg','-v','error','-i',str(video),'-f','null','-'],capture_output=True,text=True,check=True)
        assert not decoded.stderr.strip();videos[view]=dict(file=binding(video),probe=probe,full_decode_passed=True)
        for page,start in enumerate(range(0,len(frames),12)):
            subset=frames[start:start+12];canvas=Image.new('RGB',(1152,((len(subset)+2)//3)*408),'#151922');draw=ImageDraw.Draw(canvas)
            for i,f in enumerate(subset):
                x=(i%3)*384;y=(i//3)*408
                with Image.open(images[f]) as im:canvas.paste(im.convert('RGB').resize((384,384)),(x,y+24))
                draw.text((x+8,y+5),f'{view}   {f/60:.3f}s',fill='white')
            target=out/f'{view}_{page+1}.png';canvas.save(target)
            sheets.append(dict(file=binding(target),view=view,frames=subset))
    write(out/'report.json',dict(status='verified_media',videos=videos,sheets=sheets,frames=frames,
        render_report=binding(args.render.resolve()),scope='Full decode with fixed-camera sampled poses. Final pose at 8 seconds; no continuous visual review or artistic acceptance.'))
    print(json.dumps(dict(status='verified_media',videos=len(videos),sheets=len(sheets))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--render',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
