"""Decode complete before/after clips and compare explicit source-time poses."""
import argparse
import json
from pathlib import Path
import subprocess
from PIL import Image, ImageDraw
from verify_sequence_objects_protocol import binding, read, write


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    reports={label:read(path.resolve()) for label,path in [('baseline',args.before),('fitted',args.after)]}
    frames=[0,280,298,300,303,306,310,315,320,330,340,342,345,349,355,375,390,400,420,480]
    cases={};sheets=[]
    for label,row in reports.items():
        r=row['result'];assert r['video_frames']==481 and r['source_frames']==961
        assert r['video_fps']==60 and r['source_fps']==120 and r['render']['framing']=='static'
        videos={}
        for view,images in r['render']['views'].items():
            assert len(images)==481
            video=Path(row['blend']).parent/'playback'/(view+'.mp4')
            probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
                '-show_entries','stream=width,height,avg_frame_rate,nb_read_frames,duration','-of','json',str(video)],text=True))['streams'][0]
            assert probe['nb_read_frames']=='481' and probe['avg_frame_rate']=='60/1'
            assert probe['width']==probe['height']==640 and abs(float(probe['duration'])-481/60)<1e-6
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(video),'-f','null','-'],capture_output=True,text=True,check=True)
            assert not decoded.stderr.strip()
            videos[view]=dict(file=binding(video),probe=probe,full_decode_passed=True)
        cases[label]=dict(videos=videos,render_report=binding(args.before.resolve() if label=='baseline' else args.after.resolve()))
    for view in ('right','three_quarter'):
        for page,start in enumerate(range(0,len(frames),10)):
            subset=frames[start:start+10]
            canvas=Image.new('RGB',(1536,((len(subset)+1)//2)*408),'#151922');draw=ImageDraw.Draw(canvas)
            for i,f in enumerate(subset):
                x=(i%2)*768;y=(i//2)*408
                for n,label in enumerate(('baseline','fitted')):
                    path=reports[label]['result']['render']['views'][view][f]
                    with Image.open(path) as im:canvas.paste(im.convert('RGB').resize((384,384)),(x+n*384,y+24))
                    draw.text((x+n*384+6,y+5),f'{label} {view} {f/60:.3f}s',fill='white')
            dest=out/f'{view}_{page+1}.png';canvas.save(dest)
            sheets.append(dict(file=binding(dest),view=view,frames=subset))
    write(out/'report.json',dict(status='verified_media',cases=cases,frames=frames,sheets=sheets,
        scope='All four complete videos decoded. Same view settings with automatic bounds; sampled paired poses do not establish continuous visual or independent artistic acceptance.'))
    print(json.dumps(dict(status='verified_media',videos=4,sheets=len(sheets),sampled_times=len(frames))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('before','after','output'):p.add_argument('--'+name,type=Path,required=True)
    main(p.parse_args())
