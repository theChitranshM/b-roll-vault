"""iPhone photos are tiled HEIC files: each one gets a preview, the right way up, and its real size.
Usage: python tests/heic.py"""
import json, os, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
with tempfile.TemporaryDirectory() as d:
    os.makedirs(f'{d}/lib'); os.environ['VAULT_CONFIG'] = json.dumps({'library': f'{d}/lib', 'data': f'{d}/data'})
    from core import ingest
    for name, size in (('wide', '2400x1800'), ('tall', '1800x2400')):
        p = f'{d}/{name}.HEIC'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc=s={size}', '-frames:v', '1', f'{d}/{name}.jpg'], check=True)
        subprocess.run(['sips', '-s', 'format', 'heic', f'{d}/{name}.jpg', '--out', p], check=True, capture_output=True)
        tiles = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=index', '-of', 'csv=p=0', p], capture_output=True, text=True).stdout.split()
        pb = ingest.probe(p); fr = ingest.make_frames(p, ingest.tag_of(p), pb)
        assert len(tiles) > 1, 'the test photo is not tiled'
        assert len(fr) == 1 and f"{pb['w']}x{pb['h']}" == size, (name, fr, pb)
        w, h = ingest._size(fr[0], 'pixelWidth', 'pixelHeight'); assert h == 480 and (w > h) == (name == 'wide'), (name, w, h)
print('HEIC OK')
