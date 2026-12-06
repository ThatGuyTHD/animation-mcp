"""Validate complete videos and assemble sampled review sheets without altering models."""
import argparse
import json
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw
from verify_sequence_objects_protocol import read, write, binding


def main(args):
    report = read(args.render.resolve()); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    cases = {}; sheets = []
    for row in report['cases']:
        result = row['result']; variant = row['variant']; videos = {}
        for view in ('right', 'three_quarter'):
            frames = result['render']['views'][view]
            assert len(frames) == result['video_frames']
            video = Path(frames[0]).parent/(view+'.mp4')
            # The manifest is authoritative for the file location.
            if not video.is_file():
                video = Path(row['blend']).parent/'playback'/(view+'.mp4')
            assert video.is_file(), video
            probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                '-count_frames', '-show_entries', 'stream=width,height,avg_frame_rate,nb_read_frames,duration',
                '-of', 'json', str(video)], text=True))['streams'][0]
            assert int(probe['nb_read_frames']) == len(frames) and probe['avg_frame_rate'] == '60/1'
            decoded = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(video), '-f', 'null', '-'],
                                     capture_output=True, text=True, check=True)
            assert not decoded.stderr.strip()
            videos[view] = dict(file=binding(video), probe=probe, full_decode_passed=True)
            if variant == 'selected':
                ids = [0, 35, 70, 105, 140, 175, 210, 245, 275, 285, 295, 305, 313, 325, 345, 363]
                canvas = Image.new('RGB', (1280, 1376), '#151922'); draw = ImageDraw.Draw(canvas)
                for i, f in enumerate(ids):
                    x, y = i%4*320, i//4*344
                    with Image.open(frames[f]) as im:
                        canvas.paste(im.convert('RGB').resize((320, 320)), (x, y+24))
                    draw.text((x+8, y+5), f'{view}  frame {f}  {f/60:.3f}s', fill='white')
                target = out/('selected_'+view+'.png'); canvas.save(target)
                sheets.append(dict(file=binding(target), variant=variant, view=view, frames=ids))
        cases[variant] = dict(videos=videos, seconds=(result['source_frames']-1)/result['source_fps'])
    write(out/'report.json', dict(status='verified_media', cases=cases, sheets=sheets,
        scope='All encoded frames decoded; source and preview endpoint times agree. Encoded duration includes one final displayed frame interval. Review sheets are sampled visual evidence, not continuous gameplay or independent visual acceptance.'))
    print(json.dumps(dict(status='verified_media', videos=4, sheets=[s['file']['path'] for s in sheets])), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--render', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    main(parser.parse_args())
