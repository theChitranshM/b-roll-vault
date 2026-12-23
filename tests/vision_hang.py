"""When macOS's accurate text reader freezes, every picture still gets an answer, once each and in order.
Usage: python tests/vision_hang.py"""
import json, os, subprocess, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with tempfile.TemporaryDirectory() as d:
    ps = [f'{d}/{i}.jpg' for i in range(4)]
    for i, p in enumerate(ps): subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc=s=640x480:n={i}', '-frames:v', '1', p], check=True)
    t = time.time(); r = subprocess.run([f'{ROOT}/tools/vision'], input='\n'.join(ps) + '\n', capture_output=True, text=True, timeout=60, env=dict(os.environ, VAULT_OCR='hang'))
    got = [json.loads(l) for l in r.stdout.splitlines()]
    assert [x['path'] for x in got] == ps, r.stdout[:400] + r.stderr
    assert all('error' not in x and x['print'] for x in got) and r.stderr.count("didn't answer") == 1, r.stderr
    print(f'VISION HANG OK: {len(got)} pictures in {time.time() - t:.0f} s')
