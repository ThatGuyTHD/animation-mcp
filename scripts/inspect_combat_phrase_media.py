"""Decode complete combat videos and compare authored phase samples in matching views."""
import argparse
import json
from pathlib import Path
import subprocess
from PIL import Image,ImageDraw
from verify_sequence_objects_protocol import read,write,binding


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    reports={row['variant']:row for row in [read(path.resolve()) for path in args.renders]}
    assert set(reports)=={'baseline','fitted'}
    program=read(args.program.resolve());events=program['markers']
    ids={0,480}
    for event in events:
        f=round(event['frame']/program['fps']*60)
        if event['name']=='Combat':ids.update((max(0,f-4),f,min(480,f+4)))
        elif event['value'] in ('counter_hit','evade','reorient','recover_guard'):ids.add(f)
    evade=next(m['frame'] for m in events if m['value']=='evade')/program['fps']*60
    ids.update(round(evade+dt*60) for dt in (.25,.5,.75,1.0))
    ids=sorted(ids);cases={};sheets=[]
    for variant,row in reports.items():
        result=row['result'];assert result['video_frames']==481 and result['source_frames']==961
        videos={}
        for view,frames in result['render']['views'].items():
            assert len(frames)==481
            video=Path(row['blend']).parent/'playback'/(view+'.mp4')
            assert str(video) in result['render']['videos']
            probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
                '-show_entries','stream=width,height,avg_frame_rate,nb_read_frames,duration','-of','json',str(video)],text=True))['streams'][0]
            assert probe['avg_frame_rate']=='60/1' and probe['nb_read_frames']=='481'
            assert abs(float(probe['duration'])-481/60)<1e-6
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(video),'-f','null','-'],capture_output=True,text=True,check=True)
            assert not decoded.stderr.strip()
            videos[view]=dict(file=binding(video),probe=probe,full_decode_passed=True)
        cases[variant]=dict(videos=videos,render_report=binding(next(p for p in args.renders if read(p.resolve())['variant']==variant)))
    for view in ('front','three_quarter'):
        for page,start in enumerate(range(0,len(ids),12)):
            subset=ids[start:start+12];canvas=Image.new('RGB',(1536,((len(subset)+2)//3)*283),'#151922');draw=ImageDraw.Draw(canvas)
            for i,f in enumerate(subset):
                x=(i%3)*512;y=(i//3)*283
                for n,variant in enumerate(('baseline','fitted')):
                    path=reports[variant]['result']['render']['views'][view][f]
                    with Image.open(path) as im:canvas.paste(im.convert('RGB').resize((256,256)),(x+n*256,y+27))
                    draw.text((x+n*256+5,y+6),f'{variant}  {f/60:.3f}s',fill='white')
            target=out/f'{view}_{page+1}.png';canvas.save(target)
            sheets.append(dict(file=binding(target),view=view,frames=subset))
    write(out/'report.json',dict(status='verified_media',cases=cases,sheets=sheets,frames=ids,
        source_pose_seconds=8.,video_display_seconds=481/60,
        scope='Every video frame decoded, with source duration preserved. Selected phase poses for author inspection; no continuous visual review or artistic acceptance.'))
    print(json.dumps(dict(status='verified_media',videos=4,sheets=len(sheets),sampled_times=len(ids))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--renders',nargs=2,type=Path,required=True)
    p.add_argument('--program',type=Path,required=True);p.add_argument('--output',type=Path,required=True);main(p.parse_args())
