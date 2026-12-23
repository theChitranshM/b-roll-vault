"""Review-queue grouping + text rules, on a synthetic library (nothing real is touched).
Checks: look-alike items form one card with pooled suggestions; one group-confirm files all of them; a text rule auto-files;
'only this one' splits an item out; nothing is deleted. Usage: python tests/queue_groups.py (needs tools/ helpers + ffmpeg)"""
import glob, os, sys, json, subprocess, tempfile, time, urllib.request, shutil, zlib, struct, random
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); PY = sys.executable
tmp = tempfile.mkdtemp(prefix='vault-qg-'); lib = f'{tmp}/library'; card = f'{tmp}/card'; home = f'{tmp}/home'
for d in (lib, f'{card}/DCIM', home): os.makedirs(d)

def png(path, rgb, w=320, h=240, seed=0, bars=False):
    rnd = random.Random(seed); rows = []
    for y in range(h):
        row = bytearray(b'\x00')
        for x in range(w):
            j = rnd.randint(-6, 6); dark = bars and (x // 20) % 2
            row += bytes(max(0, min(255, (20 if dark else c) + j)) for c in rgb)
        rows.append(bytes(row))
    raw = b''.join(rows); ch = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))

COL = {'red-things': (210, 50, 50), 'blue-things': (50, 70, 210), 'green-things': (50, 190, 80)}
for cat, rgb in COL.items():
    os.makedirs(f'{lib}/Photos/{cat}/all/2024', exist_ok=True)
    for i in range(14): png(f'{lib}/Photos/{cat}/all/2024/IMG_2024-0{1 + i % 9}-1{i % 9}_120000_{cat}_{i}.png', tuple(min(255, max(0, c + i * 3 - 20)) for c in rgb), seed=i)
# one "shoot": 4 near-identical grey/purple-ish shots the model cannot place confidently, taken minutes apart
for i in range(4): png(f'{card}/DCIM/IMG_2025-03-15_13{i}000.png', (128, 90, 140), seed=300 + i)
png(f'{card}/DCIM/IMG_2025-03-15_140000.png', (200, 200, 40), seed=400, bars=True)            # a different-looking item
png(f'{card}/DCIM/IMG_2025-03-16_120000_receipt.png', (150, 150, 150), seed=500, bars=True)   # file name hits the rule → auto-files (auto_conf 1.0: the toy colour model may not file anything by itself)
cfg = {'name': 'QG', 'library': lib, 'data': f'{tmp}/data', 'port': 8797, 'adapters': [], 'exclude': ['00_INBOX'], 'chapters': [{'name': 'colours'}],
       'ingest': {'min_free_gb': 0.1, 'auto_conf': 1.0}, 'rules': [{'match': 'RECEIPT|invoice', 'folder': 'red-things/all', 'chapter': 'colours'}]}
env = dict(os.environ, VAULT_CONFIG=json.dumps(cfg), HOME=home)
subprocess.run([PY, '-m', 'core.build'], cwd=ROOT, env=env, check=True, capture_output=True)
subprocess.run([PY, '-m', 'core.autotag', 'train'], cwd=ROOT, env=env, check=True, capture_output=True)
srv = subprocess.Popen([PY, 'server/vault.py'], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    def call(p, body=None):
        r = urllib.request.Request(f'http://127.0.0.1:8797{p}', data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
        return json.load(urllib.request.urlopen(r, timeout=120))
    for _ in range(80):
        try: call('/api/config'); break
        except Exception: time.sleep(0.5)
    n0 = call('/api/stats')['total']
    call('/api/ingest/import', {'path': card})
    for _ in range(200):
        js = call('/api/ingest/jobs')
        if js and not any(j['running'] for j in js) and len(js) >= 2: break
        time.sleep(1)
    assert not [e for j in js for e in j['errors']], js
    q = call('/api/queue'); n1 = call('/api/stats')['total']
    print(f'1. rule: {n1 - n0} auto-filed, {len(q["items"])} queued')
    assert n1 - n0 == 1, 'the receipt rule must auto-file exactly the one matching item'
    it = next(x for x in call('/api/search?q=receipt&limit=5')['items']); assert it['category'] == 'red-things', it
    assert call('/api/ai')['rule'] == 1, 'AI meter counts it as sorted by rule'
    assert len(q['items']) == 5 and len(os.listdir(f'{card}/DCIM')) == 6, 'source untouched'
    print('2. grouping:', [g['size'] for g in q['groups']])
    big = q['groups'][0]; assert big['size'] == 4, q['groups']
    assert len(big['suggest']) == 3 and all(0 <= s['p'] <= 1 for s in big['suggest']), big
    assert sum(g['size'] for g in q['groups']) == 5 and len(q['groups']) == 2
    print('3. only this one: split one item out of the group')
    one = big['keys'][0]; q2 = call(f'/api/queue?split={one}')
    assert sorted(g['size'] for g in q2['groups']) == [1, 1, 3] and any(g['keys'] == [one] for g in q2['groups'])
    r = call('/api/queue/confirm-group', {'keys': [one], 'folder': 'blue-things/all'}); assert r['filed'] == 1
    left = [k for k in big['keys'] if k != one]
    print('4. one group pick files the rest and teaches the model')
    c0 = len(open(f'{tmp}/data/corrections.jsonl').read().splitlines())
    r = call('/api/queue/confirm-group', {'keys': left, 'folder': 'green-things/all'}); assert r['filed'] == 3 and not r['missing'], r
    assert len(open(f'{tmp}/data/corrections.jsonl').read().splitlines()) == c0 + 3, 'every member teaches the model'
    assert call('/api/stats')['total'] == n1 + 4
    assert [x['key'] for x in call('/api/queue')['items']] == [x['key'] for x in q['items'] if x['key'] not in big['keys']]
    print('5. rescore keeps the remaining item queued'); rs = call('/api/queue/rescore', {}); assert rs['queued'] == 1 and not rs['filed'] and not rs['errors'], rs
    assert call('/api/queue/confirm-group', {'keys': ['nope'], 'folder': 'x/y'})['missing'] == ['nope']
    print('6. not b-roll: out of the queue, kept aside, never in the library'); it = call('/api/queue')['items'][0]; n = call('/api/stats')['total']
    assert call('/api/queue/not-broll', {'keys': [it['key'], 'nope']}) == {'set_aside': 1}
    assert not call('/api/queue')['items'] and call('/api/stats')['total'] == n and not os.path.exists(it['path'])
    assert os.path.exists(f"{lib}/00_INBOX/_not-broll/{os.path.basename(it['path'])}"), 'the file is kept'
    assert not glob.glob(f"{tmp}/data/**/*{it['key']}*", recursive=True), 'its previews and text are gone'
    call('/api/ingest/process', {}); time.sleep(3); assert not call('/api/queue')['items'], 'it does not come back'
    print('QUEUE GROUPS OK: rule auto-file → grouped card → split → group confirm → rescore')
finally:
    srv.terminate(); shutil.rmtree(tmp, ignore_errors=True)
