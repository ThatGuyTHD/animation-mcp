"""Render body support variants with the existing source-skin replay verifier."""
import argparse
from pathlib import Path
import render_aim_workflows as render


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--variants', nargs='+', choices=['baseline', 'fitted'], default=['baseline', 'fitted'])
    args = p.parse_args(); args.labels = ['lying']
    # A higher three-quarter view exposes the existing floor under the lying skin.
    # The cardinal side view remains unchanged and shows the full silhouette.
    assert render.CODE.count('camera_elevation=.20') == 1
    render.CODE = render.CODE.replace('camera_elevation=.20', 'camera_elevation=.45')
    render.main(args)
