"""Extract window video samples for visual inspection; decoding is not acceptance."""
import argparse
import hashlib
from pathlib import Path
import subprocess
from PIL import Image, ImageDraw
from verify_sequence_objects_protocol import read,write,binding


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    report=read(args.protocol/'report.json');assert report['status']=='passed'
    records=[]
    for case in report['cases']:
        video=Path(case['capture']['path']);assert binding(video)['sha256']==case['capture']['sha256']
        # Keep the expected viewport area visible. The viewer must establish
        # that it shows the live Client; decoding and hashes cannot prove this.
        # Labels name recording time, not AnimationTrack time.
        sheet=Image.new('RGB',(1280,668),'#171e2a');draw=ImageDraw.Draw(sheet);samples=[]
        for index,seconds in enumerate(getattr(args,'times',(2.,2.7,3.4,4.1))):
            frame=out/(case['label']+f'_{seconds:.1f}s.png')
            subprocess.run(['ffmpeg','-v','error','-ss',str(seconds),'-i',str(video),'-frames:v','1','-update','1',str(frame)],check=True,timeout=20)
            with Image.open(frame) as image:
                assert image.size==(1920,1010)
                viewport=image.crop((0,143,1647,938)).resize((640,309),Image.Resampling.LANCZOS)
            x=(index%2)*640;y=(index//2)*334
            draw.text((x+12,y+7),case['label']+f' | recording {seconds:.1f}s',fill='white')
            sheet.paste(viewport,(x,y+25));samples.append(dict(recording_seconds=seconds,file=binding(frame)))
        target=out/(case['label']+'_sheet.png');sheet.save(target)
        records.append(dict(label=case['label'],video=binding(video),sheet=binding(target),samples=samples,
            probe=case['capture']['probe'],full_decode_passed=case['capture']['full_decode_passed']))
    write(out/'report.json',dict(status='decoded_samples',cases=records,visual_content_verified=False,
        client_viewport_verified=False,continuous_playback_visually_reviewed=False,
        scope='Decoded window videos and four sampled frames per case. Live Client content, motion visibility and artistic quality require separate visual inspection.'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--protocol',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--times',type=float,nargs=4,default=(2.,2.7,3.4,4.1),help='Four recording timestamps to inspect; not AnimationTrack time')
    main(p.parse_args())
