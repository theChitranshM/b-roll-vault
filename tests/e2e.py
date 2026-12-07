"""End-to-end test on a synthetic library (nothing real is touched): learn → ingest a "card" → auto-file / queue → confirm → tidy → undo.
Usage: python tests/e2e.py   (needs the compiled helpers in tools/ and ffmpeg)"""
import os, sys, json, subprocess, tempfile, time, urllib.request, shutil, zlib, struct, random
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); PY = sys.executable
tmp = tempfile.mkdtemp(prefix='vault-e2e-'); lib = f'{tmp}/library'; card = f'{tmp}/card'; home = f'{tmp}/home'
for d in (lib, f'{card}/DCIM', f'{home}/Downloads'): os.makedirs(d)

def png(path, rgb, w=320, h=240, seed=0):
    rnd = random.Random(seed); rows = []
    for y in range(h):
        row = bytearray(b'\x00')
        for x in range(w):
            j = rnd.randint(-12, 12); row += bytes(max(0, min(255, c + j + (30 if (x // 40 + y // 40) % 2 else 0))) for c in rgb)
        rows.append(bytes(row))
    raw = b''.join(rows); ch = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))

COL = {'red-things': (210, 50, 50), 'blue-things': (50, 70, 210), 'green-things': (50, 190, 80)}
for cat, rgb in COL.items():
    os.makedirs(f'{lib}/Photos/{cat}/all/2024', exist_ok=True)
    for i in range(14): png(f'{lib}/Photos/{cat}/all/2024/IMG_2024-0{1 + i % 9}-1{i % 9}_120000_{cat}_{i}.png', tuple(min(255, max(0, c + i * 3 - 20)) for c in rgb), seed=i + hash(cat) % 50)
for i, (cat, rgb) in enumerate([('red-things', (215, 55, 45)), ('blue-things', (45, 75, 205)), ('green-things', (55, 185, 90)), ('red-things', (200, 60, 60))]):
    png(f'{card}/DCIM/IMG_2025-03-1{i}_130000.png', rgb, seed=100 + i)
png(f'{card}/DCIM/IMG_2025-03-15_130000.png', (128, 128, 128), seed=200); png(f'{card}/DCIM/IMG_2025-03-16_130000.png', (150, 60, 150), seed=201)   # ambiguous on purpose → review queue
big = open(f'{home}/Downloads/dup_a.bin', 'wb'); big.write(os.urandom(2_000_000)); big.close(); shutil.copy(f'{home}/Downloads/dup_a.bin', f'{home}/Downloads/dup_b.bin')
cfg = {'name': 'E2E', 'library': lib, 'data': f'{tmp}/data', 'port': 8798, 'adapters': [], 'exclude': ['00_INBOX'],
       'chapters': [{'name': 'colours'}], 'ingest': {'min_free_gb': 0.1, 'auto_conf': 0.9}, 'tidy': {'roots': [f'{home}/Downloads'], 'protect': [], 'min_mb': 1}}
env = dict(os.environ, VAULT_CONFIG=json.dumps(cfg), HOME=home)
print('1. build index over the synthetic library'); subprocess.run([PY, '-m', 'core.build'], cwd=ROOT, env=env, check=True, capture_output=True)
subprocess.run([PY, '-m', 'core.autotag', 'train'], cwd=ROOT, env=env, check=True, capture_output=True)
srv = subprocess.Popen([PY, 'server/vault.py'], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    def call(p, body=None):
        r = urllib.request.Request(f'http://127.0.0.1:8798{p}', data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
        return json.load(urllib.request.urlopen(r, timeout=120))
    for _ in range(80):
        try: call('/api/config'); break
        except Exception: time.sleep(0.5)
    n0 = call('/api/stats')['total']; assert n0 == 42, n0
    print('2. card detected as a source');
    srcs = call('/api/ingest/sources'); print('   sources listed:', len(srcs), '(the temp card is not under /Volumes, so it is imported by path)')
    print('3. import + sort the card'); call('/api/ingest/import', {'path': card})
    for _ in range(200):
        js = call('/api/ingest/jobs')
        if js and not any(j['running'] for j in js) and len(js) >= 2: break
        time.sleep(1)
    errs = [e for j in js for e in j['errors']]; assert not errs, errs
    q = call('/api/queue')['items']; n1 = call('/api/stats')['total']
    print(f'   auto-filed {n1 - n0}, queued {len(q)} (of 6)'); assert (n1 - n0) + len(q) == 6 and len(q) >= 1, 'ambiguous items must reach the review queue'
    assert len(os.listdir(f'{tmp}/card/DCIM')) == 6, 'source must be untouched'
    for it in q: call('/api/queue/confirm', {'key': it['key'], 'folder': (it['suggest'][0]['folder'] if it['suggest'] else 'red-things/all')})
    assert call('/api/stats')['total'] == n0 + 6 and not call('/api/queue')['items']
    r = call('/api/search?q=red&limit=5'); assert r['total'] >= 1
    print('4. learn from corrections'); assert call('/api/learn', {})['trained_on'] >= 42
    print('5. tidy: scan, find the duplicate, move to Trash, undo')
    call('/api/tidy/scan', {})
    for _ in range(100):
        pl = call('/api/tidy/plan')
        if pl.get('items') is not None and pl['items']: break
        time.sleep(0.5)
    dups = [x for x in pl['items'] if x['group'] == 'duplicate']; assert len(dups) == 1, pl['items']
    res = call('/api/tidy/apply', {'ns': [dups[0]['n']]}); assert res['moved'] == 1 and not os.path.exists(dups[0]['path'])
    b = call('/api/tidy/batches')[0]['batch']; assert call('/api/tidy/undo', {'batch': b})['restored'] == 1 and os.path.exists(dups[0]['path'])
    print('6. AI meter'); ai = call('/api/ai'); assert ai['total'] == 48, ai
    print('7. phone endpoints without an adapter'); assert call('/api/phone/items').get('error') and call('/api/phone/sync') == {'refused': []}
    print('E2E OK: import → local tagging → file/queue → confirm → learn → tidy → undo')
finally:
    srv.terminate(); shutil.rmtree(tmp, ignore_errors=True)
