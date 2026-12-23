"""Phone sync test with a FAKE phone: fake listing, fake tool dir, fake phone_srv (never touches a real phone or real folders).
Proves: locked phone stops cleanly · copies land in the right place, size-verified · second run copies nothing · refused items are listed
and skipped · STOP works and resumes · AirDrop folder is ingested once · a sync never deletes (every file hash is checked before/after) ·
only old videos with a checked copy can be ticked, and only the ticked ones leave the (fake) phone.
Usage: python tests/phone_sync.py"""
import os, sys, json, subprocess, tempfile, time, urllib.request, shutil, hashlib, random, glob
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); PY = sys.executable
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'tests'))
tmp = tempfile.mkdtemp(prefix='vault-phone-'); lib = f'{tmp}/library'; wd = f'{tmp}/work/phone'; tools = f'{tmp}/tools/phone'; phone = f'{tmp}/phonefiles'
home = f'{tmp}/home'; arch = f'{tmp}/Phone Photos'; watch = f'{home}/Downloads/AirDrop-phone'
for d in (lib, wd, f'{wd}/queue', tools, phone, home, watch): os.makedirs(d)
PAT = f'{tools}/phone_srv serve'   # pgrep -f pattern that matches only the fake server below

def png(path, rgb, seed):
    rnd = random.Random(seed); w, h = 320, 240; raw = b''
    for y in range(h):
        raw += b'\x00' + bytes(max(0, min(255, c + rnd.randint(-12, 12) + (30 if (x // 40 + y // 40) % 2 else 0))) for x in range(w) for c in rgb)
    import zlib, struct
    ch = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))
def jpg(path, rgb, seed):
    png(path + '.png', rgb, seed); subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', path + '.png', path], check=True); os.remove(path + '.png')

# --- the fake phone: files + a listing ---
items = []   # listing rows
def add_item(name, folder, date, rgb, seed, video=False):
    key = f'{folder}__{name}'
    if video: subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', f'color=c=0x{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}:s=320x240:d=1', '-pix_fmt', 'yuv420p', f'{phone}/{key}'], check=True)
    else: jpg(f'{phone}/{key}', rgb, seed)
    items.append({'key': key, 'name': name, 'orig': name, 'folder': folder, 'date': date + 'T10:00:00Z', 'size': os.path.getsize(f'{phone}/{key}'),
                  'uti': 'public.movie' if video else 'public.image', 'duration': 1 if video else 0, 'w': 320, 'h': 240})
def write_listing(): json.dump(items, open(f'{tmp}/listing.json', 'w'))
add_item('IMG_1001.JPG', '202403_a', '2024-03-05', (210, 50, 50), 1); add_item('IMG_1002.JPG', '202403_a', '2024-03-09', (50, 70, 210), 2)
add_item('IMG_1003.JPG', '202405_a', '2024-05-20', (50, 190, 80), 3); add_item('IMG_1004.MOV', '202405_a', '2024-05-21', (200, 120, 30), 4, video=True)
add_item('IMG_1005.JPG', '202405_a', '2024-05-22', (120, 40, 160), 5)   # the phone refuses this one over USB
write_listing(); REFUSE = {'202405_a__IMG_1005.JPG'}; json.dump(sorted(REFUSE), open(f'{tmp}/refuse.json', 'w'))

# --- fake tools (a delete before /tmp/ALLOW exists is recorded as a violation) ---
open(f'{tools}/phone', 'w').write(f"#!/bin/sh\n[ -f '{tmp}/LOCKED' ] && {{ echo 'device locked'; exit 1; }}\ncp '{tmp}/listing.json' \"$2\"\n")
open(f'{tools}/evict', 'w').write(f"#!/bin/sh\necho \"$1\" >> '{tmp}/evict.log'\n")
open(f'{tools}/phone_srv', 'w').write(f"""#!{PY}
# {PAT}
import os, sys, json, time, shutil
Q = sys.argv[2]; phone = {phone!r}; refuse = set(json.load(open({tmp + '/refuse.json'!r})))
while True:
    if os.path.exists(Q + '/STOP'): sys.exit(0)
    for j in sorted(os.listdir(Q)):
        if not j.endswith('.job'): continue
        os.rename(f'{{Q}}/{{j}}', f'{{Q}}/{{j}}.running'); job = json.load(open(f'{{Q}}/{{j}}.running'))
        open({tmp + '/jobs.log'!r}, 'a').write(json.dumps(job) + '\\n')
        if job['mode'] == 'delete' and os.path.exists({tmp + '/ALLOW'!r}):
            L = json.load(open({tmp + '/listing.json'!r})); go = [r for r in L if r['key'] in job['keys'] and job['expect'].get(r['key']) == r['size'] and job['approved'].startswith('owner:')]
            json.dump([r for r in L if r not in go], open({tmp + '/listing.json'!r}, 'w'))
        elif job['mode'] != 'get': open({tmp + '/VIOLATION'!r}, 'w').write(job['mode'])
        else:
            for k in job['keys']:
                time.sleep(float(open({tmp + '/delay'!r}).read() or 0) if os.path.exists({tmp + '/delay'!r}) else 0)
                if k not in refuse: shutil.copy(f'{{phone}}/{{k}}', job['dir'] + '/' + k)
        os.rename(f'{{Q}}/{{j}}.running', f'{{Q}}/{{j}}.done')
    time.sleep(0.1)
""")
for f in ('phone', 'evict', 'phone_srv'): os.chmod(f'{tools}/{f}', 0o755)

# seed library so the tagger has something to learn from
for cat, rgb in {'red-things': (210, 50, 50), 'blue-things': (50, 70, 210), 'green-things': (50, 190, 80)}.items():
    os.makedirs(f'{lib}/Photos/{cat}/all/2023', exist_ok=True)
    for i in range(14): png(f'{lib}/Photos/{cat}/all/2023/IMG_2023-0{1 + i % 9}-1{i % 9}_120000_{cat}_{i}.png', tuple(min(255, max(0, c + i * 3 - 20)) for c in rgb), i + 7)
cfg = {'name': 'PHONE', 'library': lib, 'data': f'{tmp}/data', 'port': 8795, 'exclude': ['00_INBOX'], 'chapters': [{'name': 'colours'}],
       'adapters': [{'type': 'phone_pipeline', 'workdir': wd, 'tools': tools, 'photos_archive': arch, 'srv_pattern': PAT, 'poll': 0.3, 'stop_wait': 1, 'in_use': f'{tmp}/in-use.json'}],
       'ingest': {'min_free_gb': 0.1, 'auto_conf': 0.9, 'watch': [watch]}, 'tidy': {'roots': [], 'protect': [], 'min_mb': 1}}
env = dict(os.environ, VAULT_CONFIG=json.dumps(cfg), HOME=home)
subprocess.run([PY, '-m', 'core.build'], cwd=ROOT, env=env, check=True, capture_output=True)
subprocess.run([PY, '-m', 'core.autotag', 'train'], cwd=ROOT, env=env, check=True, capture_output=True)
srv = subprocess.Popen([PY, "server/vault.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=open(f"{tmp}/err.log", "w"))

def call(p, body=None):
    r = urllib.request.Request(f'http://127.0.0.1:8795{p}', data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(r, timeout=120))
def run_sync():
    r = call('/api/phone/sync', {}); assert r.get('started'), r
    for _ in range(600):
        time.sleep(0.5); j = call('/api/phone/sync')
        if not j.get('running'): return j
    raise AssertionError('sync did not finish')
def snapshot():   # every file under the phone, archive, library and watch folder with its hash: must only ever grow
    out = {}
    for root in (phone, arch, lib, watch):
        for d, _, fs in os.walk(root):
            for f in fs:
                p = os.path.join(d, f); out[p] = hashlib.md5(open(p, 'rb').read()).hexdigest() if os.path.getsize(p) < 5e6 else os.path.getsize(p)
    return out
def only_grew(before, after, why):
    assert not [p for p in before if p not in after and not p.startswith(f'{lib}/00_INBOX')], f'{why}: files vanished'   # inbox files move into their final folder when filed
    assert not [p for p in before if p in after and after[p] != before[p] and p.startswith((phone, arch))], f'{why}: a file changed'
def lib_files(): return sorted(glob.glob(f'{lib}/**/*.*', recursive=True))
try:
    for _ in range(80):
        try: call('/api/config'); break
        except Exception: time.sleep(0.5)
    n0 = call('/api/stats')['total']; assert n0 == 42, n0
    print('1. phone locked: stops with a plain message, no loop'); open(f'{tmp}/LOCKED', 'w').close()
    j = run_sync(); assert j['steps'][0]['status'] == 'failed' and 'locked' in j['steps'][0]['detail'].lower(), j['steps'][0]; assert not os.path.exists(arch)
    os.remove(f'{tmp}/LOCKED')
    print('2. first sync'); s0 = snapshot(); j = run_sync()
    assert all(s['status'] in ('done', 'attention', 'skipped') for s in j['steps']), j['steps']
    assert j['new'] == {'photos': 4, 'videos': 1, 'live': 0, 'waiting_airdrop': 0}, j['new']
    for k, sub in (('IMG_1001.JPG', '2024/2024-03'), ('IMG_1002.JPG', '2024/2024-03'), ('IMG_1003.JPG', '2024/2024-05')):
        p = f'{arch}/{sub}/202403_a__{k}'.replace('202403_a', '202405_a' if '05' in sub else '202403_a'); assert os.path.getsize(p) == next(i['size'] for i in items if i['name'] == k), p
    assert not os.path.exists(f'{arch}/2024/2024-05/202405_a__IMG_1005.JPG'), 'refused item must not be copied'
    assert j['steps'][1]['status'] == 'attention' and [x['name'] for x in j['refused']] == ['IMG_1005.JPG'], (j['steps'][1], j['refused'])
    assert j['steps'][2]['status'] in ('done', 'attention'), j['steps'][2]
    n1 = call('/api/stats')['total']; q = call('/api/queue')['items']
    print(f'   searchable {n0} → {n1}, review queue {len(q)}'); assert n1 - n0 + len(q) == 4, 'photos + video are all tagged (filed or queued)'
    assert all(os.path.exists(f'{arch}/2024/{m}') for m in ('2024-03', '2024-05')); assert not os.path.exists(f'{tmp}/VIOLATION')
    assert len(glob.glob(f'{arch}/**/*.JPG', recursive=True)) == 3, 'backup copies must stay in the archive (library gets copies)'
    only_grew(s0, snapshot(), 'sync 1')
    print('3. second sync copies nothing'); jobs_before = len(open(f'{tmp}/jobs.log').read().splitlines()); s1 = snapshot(); lf = lib_files(); n2 = call('/api/stats')['total']
    j = run_sync(); assert j['new'] == {'photos': 0, 'videos': 0, 'live': 0, 'waiting_airdrop': 0} or j['total'] == 0, j['new']
    assert len(open(f'{tmp}/jobs.log').read().splitlines()) == jobs_before, 'no phone job on the second run'
    assert snapshot() == s1 and lib_files() == lf and call('/api/stats')['total'] == n2, 'second run changed something'
    print('4. STOP mid-run, then resume'); add_item('IMG_1006.JPG', '202406_a', '2024-06-02', (90, 200, 200), 6); add_item('IMG_1007.JPG', '202406_a', '2024-06-03', (200, 90, 200), 7)
    write_listing(); open(f'{tmp}/delay', 'w').write('6'); s2 = snapshot(); r0 = call('/api/phone/sync', {}); time.sleep(4); assert r0.get('started'), r0; assert call('/api/phone/stop', {})['stopping'], call('/api/phone/sync')
    for _ in range(100):
        j = call('/api/phone/sync')
        if not j['running']: break
        time.sleep(0.5)
    assert any(s['status'] == 'stopped' for s in j['steps']), j['steps']
    os.remove(f'{tmp}/delay'); j = run_sync(); assert all(s['status'] in ('done', 'attention', 'skipped') for s in j['steps']), j['steps']
    assert os.path.exists(f'{arch}/2024/2024-06/202406_a__IMG_1006.JPG') and os.path.exists(f'{arch}/2024/2024-06/202406_a__IMG_1007.JPG')
    got = set(open(f'{tmp}/data/ledger.jsonl').read().split('"')) | {x['path'] for x in call('/api/queue')['items']}
    assert all(f'{arch}/2024/2024-06/202406_a__IMG_100{n}.JPG' in got for n in (6, 7)), 'a photo copied before the stop is still tagged after it'
    assert open(f'{wd}/to_tag.txt').read() == '', 'nothing left to tag'
    only_grew(s2, snapshot(), 'stop/resume')
    print('5. refused list + AirDrop folder (ingested once, same ledger)'); assert [x['name'] for x in call('/api/phone/sync')['refused']] == ['IMG_1005.JPG']
    shutil.copy(f'{phone}/202405_a__IMG_1005.JPG', f'{watch}/IMG_1005.JPG'); s3 = snapshot(); n3 = call('/api/stats')['total']; q3 = len(call('/api/queue')['items'])
    j = run_sync(); n4 = call('/api/stats')['total']; q4 = len(call('/api/queue')['items']); assert (n4 - n3) + (q4 - q3) == 1, (n3, n4, q3, q4)
    assert call('/api/phone/sync')['refused'][0]['arrived'] is True, 'refused item shows as arrived'; assert os.path.exists(f'{watch}/IMG_1005.JPG'), 'AirDrop source stays'
    j = run_sync(); assert call('/api/stats')['total'] == n4 and len(call('/api/queue')['items']) == q4, 'AirDrop file must not be ingested twice'
    only_grew(s3, snapshot(), 'airdrop')
    print('6. what can come off: old videos with a checked copy, never photos')
    assert not os.path.exists(f'{tmp}/VIOLATION'), 'a sync asked the phone for something other than get'
    today = time.strftime('%Y-%m-%d')
    for n in range(1, 10): add_item(f'IMG_20{n:02d}.MOV', '202407_a', '2024-07-0%d' % n, (20 * n, 90, 250 - 20 * n), 30 + n, video=True)
    add_item('IMG_2050.MOV', '202612_a', today, (10, 200, 10), 60, video=True); write_listing(); run_sync()
    for it in call('/api/queue')['items']: call('/api/queue/confirm', {'key': it['key'], 'folder': 'red-things/all'})
    assert call('/api/phone/plan')['safe'] == [], 'no open-edits list yet: everything stays'
    state = [json.loads(l) for l in open(f'{wd}/ingest_state.jsonl')]; idof = {s['key'].split('__')[-1]: s['id'] for s in state}
    json.dump([idof['IMG_2001.MOV'], 'IMG_2009.MOV'], open(f'{tmp}/in-use.json', 'w')); pl = call('/api/phone/plan'); names = {x['name'] for x in pl['safe']}
    assert names == {'IMG_1004.MOV'} | {f'IMG_200{n}.MOV' for n in range(2, 9)}, (names, pl['held'])
    by = {x['name']: x for x in pl['safe']}
    def refused(path, body, code, **h):
        r = urllib.request.Request(f'http://127.0.0.1:8795{path}', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json', **h})
        try: urllib.request.urlopen(r, timeout=30)
        except urllib.error.HTTPError as e: assert e.code == code, (e.code, code); return
        raise AssertionError(f'{path} went through')
    one = [by['IMG_1004.MOV']['key']]
    refused('/api/phone/remove', {'keys': one, 'count': 1}, 403, **{'Content-Type': 'text/plain'})   # what a form on another site can send
    refused('/api/phone/remove', {'keys': one, 'count': 1}, 403, Origin='https://evil.example'); refused('/api/phone/remove', {'keys': one, 'count': 1}, 403, Host='evil.example:8795')
    refused('/api/phone/remove', {'keys': one, 'count': 2}, 409); refused('/api/phone/remove', {'keys': ['202612_a__IMG_2050.MOV'], 'count': 1}, 409)
    call('/api/phone/keep', {'keys': [by['IMG_2008.MOV']['key']]}); assert 'IMG_2008.MOV' not in {x['name'] for x in call('/api/phone/plan')['safe']}
    print('7. only the ticked ones leave, by name and size, and a lost copy keeps its original')
    tick = ['IMG_1004.MOV'] + [f'IMG_200{n}.MOV' for n in range(2, 8)]; keys = [by[n]['key'] for n in tick]; open(f'{tmp}/ALLOW', 'w').close()
    for i in items:   # the phone renames its folders between listings: IMG_2003 takes the key IMG_1004 had room for
        if i['name'] == 'IMG_2003.MOV': i['key'] = '202407_b__IMG_2003.MOV'
    write_listing(); lost = next(p for p in lib_files() if idof['IMG_2002.MOV'] in p); os.rename(lost, f'{tmp}/lost.mov'); 
    refused('/api/phone/remove', {'keys': keys, 'count': len(keys)}, 409)   # the page is out of date now that a copy is gone
    keys = [by[n]['key'] for n in tick if n != 'IMG_2002.MOV']; assert call('/api/phone/remove', {'keys': keys, 'count': len(keys)})['started']
    for _ in range(240):
        time.sleep(0.5); job = call('/api/phone/plan')['job']
        if not job['running']: break
    left = {r['name'] for r in json.load(open(f'{tmp}/listing.json'))}
    assert job.get('removed') == 6 and not job.get('error'), (job, open(f'{wd}/server.log').read()[-900:])
    assert left == {i['name'] for i in items} - set(tick) | {'IMG_2002.MOV'}, left
    assert len(open(f'{wd}/deleted/removed.jsonl').read().splitlines()) == 6 and not os.path.exists(f'{tmp}/VIOLATION')
    print('PHONE SYNC OK: lock → copy → idempotent → stop/resume → refused + AirDrop → a sync never deletes → only ticked old videos leave')
finally:
    srv.terminate(); subprocess.run(['pkill', '-f', PAT], capture_output=True); shutil.rmtree(tmp, ignore_errors=True)
