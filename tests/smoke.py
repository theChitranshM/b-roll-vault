"""Smoke test: build an index over a tiny generated library, start the server on a spare port, hit every endpoint.
Usage: python tests/smoke.py   (needs the compiled helpers in tools/)"""
import os, sys, json, subprocess, tempfile, time, urllib.request, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(prefix='vault-smoke-'); lib = os.path.join(tmp, 'library', 'Trips', '2024'); os.makedirs(lib)
for i, (w, h, c) in enumerate([(300, 500, 'red'), (500, 300, 'blue'), (300, 500, 'red')]):   # 2 near-identical + 1 different
    p = os.path.join(lib, f'IMG_2024-05-0{i+1}_120000.png')
    subprocess.run(['python3', '-c', f"""
import zlib,struct
w,h={w},{h}; px=bytes({ {'red':[220,40,40],'blue':[40,60,220]}[c] })
raw=b''.join(b'\\x00'+px*w for _ in range(h))
def ch(t,d): return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
open({p!r},'wb').write(b'\\x89PNG\\r\\n\\x1a\\n'+ch(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+ch(b'IDAT',zlib.compress(raw))+ch(b'IEND',b''))"""], check=True)
cfg = {'name': 'Smoke', 'library': os.path.join(tmp, 'library'), 'data': os.path.join(tmp, 'data'), 'port': 8799, 'adapters': [],
       'chapters': [{'name': 'trips', 'match': 'red|blue'}, {'name': 'everyday'}]}
env = dict(os.environ, VAULT_CONFIG=json.dumps(cfg))
py = sys.executable
subprocess.run([py, '-m', 'core.build'], cwd=ROOT, env=env, check=True)
subprocess.run([py, '-m', 'core.build', '--no-vision'], cwd=ROOT, env=env, check=True)   # a quick refresh keeps the look index (it once wiped 9,426 of them)
import numpy as np; look = np.load(os.path.join(tmp, 'data', 'look.npy')); assert (np.linalg.norm(look, axis=1) > 0).all(), 'a quick refresh emptied the look index'
srv = subprocess.Popen([py, 'server/vault.py'], cwd=ROOT, env=env)
try:
    get = lambda p: json.load(urllib.request.urlopen(f'http://127.0.0.1:8799{p}', timeout=20))
    for _ in range(60):
        try: get('/api/config'); break
        except Exception: time.sleep(0.5)
    s = get('/api/search?q=red'); assert s['total'] >= 1, s
    it = get('/api/item/' + s['items'][0]['id']); assert 'looks_like' in it and 'labels' in it
    for p in ('/api/facets', '/api/stats', '/api/timeline', '/api/dups', '/api/places', '/api/bins', '/api/ops', '/api/onthisday'): get(p)
    req = urllib.request.Request('http://127.0.0.1:8799/api/kit', data=json.dumps({'lines': ['a red wall']}).encode(), headers={'Content-Type': 'application/json'})
    assert json.load(urllib.request.urlopen(req))[0]['items']
    print('SMOKE OK:', s['total'], 'results;', get('/api/stats')['total'], 'items')
finally:
    srv.terminate(); shutil.rmtree(tmp, ignore_errors=True)
