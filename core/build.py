"""Build the Vault index for the library in config.json.
  scan → adapters (optional extra metadata) → thumbnails (QuickLook; cloud files stay online-only) → Apple Vision tags
  (labels, text in image, faces, look vector) → chapters → SQLite + FTS5 → meaning vectors (on-device) + look vectors → duplicates.
Usage: python -m core.build [--no-thumbs] [--no-vision]   (run from the repo root; needs numpy)"""
import os, sys, json, re, fcntl, hashlib, sqlite3, subprocess, tempfile, importlib, struct, collections, concurrent.futures as cf
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.config import load
from core.scan import scan

CFG = load(); D = CFG['data']; T = os.path.join(D, 'thumbs'); TOOLS = os.path.join(CFG['root'], 'tools')
log = lambda *a: print(*a, flush=True)

def jpeg_size(p):
    try:
        with open(p, 'rb') as f:
            f.read(2)
            while True:
                m, = struct.unpack('>H', f.read(2)); ln, = struct.unpack('>H', f.read(2))
                if 0xFFC0 <= m <= 0xFFCF and m not in (0xFFC4, 0xFFC8, 0xFFCC):
                    f.read(1); h, w = struct.unpack('>HH', f.read(4)); return w, h
                f.seek(ln - 2, 1)
    except Exception: return 0, 0

def thumbs(rows, workers=8, size=480):
    todo = [r for r in rows if not os.path.exists(f"{T}/{r['id']}.jpg")]
    log(f'thumbnails: {len(todo)} to make')
    def batch(b):
        with tempfile.TemporaryDirectory() as td:
            try: subprocess.run(['qlmanage', '-t', '-s', str(size), '-o', td] + [r['path'] for r in b], capture_output=True, timeout=240)
            except subprocess.TimeoutExpired: pass
            for r in b:
                p = f"{td}/{r['name']}.png"
                if os.path.exists(p): subprocess.run(['sips', '-s', 'format', 'jpeg', '-s', 'formatOptions', '70', p, '--out', f"{T}/{r['id']}.jpg"], capture_output=True)
    with cf.ThreadPoolExecutor(workers) as ex:
        for n, _ in enumerate(ex.map(batch, [todo[i:i + 10] for i in range(0, len(todo), 10)])):
            if n % 50 == 0: log(f'  thumbnails {min(len(todo), (n + 1) * 10)}/{len(todo)}')

def vision(rows, new=True):   # new=False: only what is already saved (--no-vision), never an empty look index
    vf = os.path.join(D, 'vision.jsonl'); have = {}
    if os.path.exists(vf):
        for l in open(vf):
            try: x = json.loads(l); have[x['id']] = x
            except Exception: pass
    todo = [r for r in rows if r['id'] not in have and os.path.exists(f"{T}/{r['id']}.jpg")]
    log(f'vision: {len(todo)} to tag ({len(have)} cached)')
    if todo and new:
        import threading
        lock = threading.Lock(); out = open(vf, 'a'); done = [0]
        def worker(chunk):
            p = subprocess.Popen([f'{TOOLS}/vision'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
            threading.Thread(target=lambda: (p.stdin.write(''.join(f"{T}/{r['id']}.jpg\n" for r in chunk)), p.stdin.close()), daemon=True).start()
            byp = {f"{T}/{r['id']}.jpg": r['id'] for r in chunk}
            for l in p.stdout:
                try: x = json.loads(l)
                except Exception: continue
                x['id'] = byp.get(x.pop('path'), '')
                with lock:
                    have[x['id']] = x; out.write(json.dumps(x) + '\n'); done[0] += 1
                    if done[0] % 500 == 0: log(f'  vision {done[0]}/{len(todo)}')
        k = max(1, min(4, os.cpu_count() or 4))
        ts = [threading.Thread(target=worker, args=(todo[i::k],)) for i in range(k)]
        [t.start() for t in ts]; [t.join() for t in ts]; out.close()
    return have

def chapters(r, rules, refine):
    text = f"{r.get('shot','')} {r.get('notes','')} {r.get('labels','')} {r.get('ocr','')}".lower()
    for ch in rules:   # date windows win (e.g. a "moving abroad" chapter = the arrival months)
        if ch.get('from') and ch['from'] <= r['date'][:10] <= ch.get('to', '9999') and r.get('chapter') not in ch.get('keep', []):
            return ch['name']
    if r.get('chapter') and r['chapter'] not in refine: return r['chapter']
    for ch in rules:
        if ch.get('match') and re.search(r'\b(' + ch['match'] + r')\b', text): return ch['name']
    return r.get('chapter') or rules[-1]['name']

def main():
    lock = open(os.path.join(D, 'build.lock'), 'w'); fcntl.flock(lock, fcntl.LOCK_EX)   # one rebuild at a time; a second one waits
    rows = scan(CFG['library'], set(CFG.get('exclude', [])), CFG.get('skip_patterns', [r'_orig\.']))
    log(f'scan: {len(rows)} files in {CFG["library"]}')
    for a in CFG.get('adapters', []):
        extra = importlib.import_module(f"adapters.{a['type']}").load(a); n = 0
        for r in rows:
            e = extra.get(r['name'])
            if e: r.update(e); n += 1
        log(f'adapter {a["type"]}: {n} matched')
    if '--no-thumbs' not in sys.argv: thumbs(rows)
    V = vision(rows, '--no-vision' not in sys.argv and os.path.exists(f'{TOOLS}/vision'))
    rules = CFG.get('chapters', [{'name': 'everything'}]); refine = set(CFG.get('refine_chapters', []))
    for r in rows:
        v = V.get(r['id'], {})
        r['labels'] = ', '.join(l[0] for l in v.get('labels', [])[:8]); r['ocr'] = v.get('text', '')[:2000]; r['faces'] = v.get('faces', 0)
        if not r.get('shot'): r['shot'] = ', '.join(l[0] for l in v.get('labels', [])[:4]) or os.path.splitext(r['name'])[0]
        if not r.get('w'):
            w, h = jpeg_size(f"{T}/{r['id']}.jpg"); r['w'], r['h'] = w, h
        if not r.get('orient'): r['orient'] = 'vertical' if r['h'] >= r['w'] else 'horizontal'
        r['chapter'] = chapters(r, rules, refine)
        r.setdefault('me', 1 if r['faces'] else 0) if not any(a.get('me_tag') for a in CFG.get('adapters', [])) else r.setdefault('me', 0)
        r['year'] = r['date'][:4]; r['month'] = r['date'][:7]
    cols = ['id', 'name', 'rel', 'path', 'kind', 'category', 'sub', 'chapter', 'year', 'date', 'month', 'season', 'tod', 'light', 'framing',
            'move', 'mood', 'beat', 'quality', 'me', 'faces', 'place', 'area', 'lat', 'lon', 'orient', 'w', 'h', 'fps', 'dur', 'audio', 'size',
            'cloud', 'drive', 'shot', 'tags', 'notes', 'labels', 'ocr', 'used']
    num = {'me', 'faces', 'lat', 'lon', 'w', 'h', 'fps', 'dur', 'audio', 'size', 'cloud'}
    db = sqlite3.connect(os.path.join(D, 'vault.db'))
    w = lambda s: re.sub(r'[_\-/]+', ' ', re.sub(r'^\d+_', '', s or '')).lower()
    def body(r): return ' '.join(str(x) for x in (r['shot'], r.get('mood'), r.get('notes'), r.get('place'), r.get('area'), w(r['category']),
        w(r['sub']), w(r['chapter']), r.get('tags'), r.get('light'), r.get('tod'), r.get('season'), r['labels'], 'me myself' if r.get('me') else '',
        'people person' if r['faces'] else '', r['kind'].lower(), r['year']) if x)
    ids = [r['id'] for r in rows]
    texts = [re.sub(r'\s+', ' ', f"{r['shot']}. {r.get('mood','')}. {w(r['sub'])} {w(r['category'])}. {r.get('place','')}. {r.get('notes','')}. {r['labels']}")[:450] for r in rows]
    marks = [hashlib.sha1(t.encode()).hexdigest()[:16] for t in texts]; M = np.zeros((len(rows), 512), dtype=np.float32); known = {}
    try:   # a description that hasn't changed keeps its vector, so a refresh after a phone sync takes seconds
        z = np.load(os.path.join(D, 'text_cache.npz')); known = dict(zip(z['marks'].tolist(), z['vectors']))
    except Exception: pass
    todo = [i for i, k in enumerate(marks) if k not in known]
    for i, k in enumerate(marks):
        if k in known: M[i] = known[k]
    out = subprocess.run([f'{TOOLS}/embed'], input='\n'.join(texts[i] for i in todo) + '\n', capture_output=True, text=True).stdout.split('\n') if todo else []
    for i, line in zip(todo, out):
        if line.strip(): M[i] = np.array(line.split(), dtype=np.float32); M[i] /= max(np.linalg.norm(M[i]), 1e-9)
    ok = np.linalg.norm(M, axis=1) > 0; log(f'meaning: {len(todo)} new, {len(rows) - len(todo)} kept')
    np.savez(os.path.join(D, 'text_cache.npz'), marks=np.array([m for m, g in zip(marks, ok) if g]), vectors=M[ok])
    L = np.zeros((len(rows), 768), dtype=np.float32)
    for i, r in enumerate(rows):
        p = V.get(r['id'], {}).get('print') or []
        if len(p) == 768: L[i] = p
    np.save(os.path.join(D, 'vectors.npy'), M); np.save(os.path.join(D, 'look.npy'), L); json.dump(ids, open(os.path.join(D, 'vector_ids.json'), 'w'))
    # everything slow is done: the database is only busy for the seconds this takes, so the Vault stays usable
    db.executescript(f'''
    DROP TABLE IF EXISTS items; DROP TABLE IF EXISTS fts; DROP TABLE IF EXISTS dups;
    CREATE TABLE items ({", ".join(c + (" REAL" if c in num else " TEXT") + (" PRIMARY KEY" if c == "id" else "") for c in cols)});
    CREATE VIRTUAL TABLE fts USING fts5(id UNINDEXED, body, ocr, tokenize="porter unicode61");
    CREATE TABLE dups (id TEXT, other TEXT, sim REAL);
    CREATE TABLE IF NOT EXISTS bins (name TEXT, id TEXT, added TEXT, PRIMARY KEY(name, id));
    CREATE TABLE IF NOT EXISTS used (id TEXT, project TEXT, added TEXT, PRIMARY KEY(id, project));
    CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, note TEXT, liked INT DEFAULT 0);''')
    db.executemany(f'INSERT OR REPLACE INTO items ({",".join(cols)}) VALUES ({",".join("?" * len(cols))})',
                   [tuple((r.get(c) if r.get(c) is not None else (0 if c in num else '')) for c in cols) for r in rows])
    db.executemany('INSERT INTO fts (id, body, ocr) VALUES (?, ?, ?)', [(r['id'], body(r), r['ocr']) for r in rows])
    # near-duplicates by look (same scene, tiny differences)
    has = np.where(np.linalg.norm(L, axis=1) > 0)[0]; pairs = []
    for s in range(0, len(has), 1000):
        blk = has[s:s + 1000]; S = L[blk] @ L[has].T
        for a, b in zip(*np.where(S > 0.96)):
            i, j = blk[a], has[b]
            if i < j: pairs.append((ids[i], ids[j], float(S[a, b])))
    db.executemany('INSERT INTO dups VALUES (?,?,?)', pairs + [(b, a, s) for a, b, s in pairs]); db.commit()
    log(f'index: {len(rows)} items · meaning vectors {int((np.linalg.norm(M,axis=1)>0).sum())} · look vectors {len(has)} · '
        f'near-duplicate pairs {len(pairs)} · chapters {dict(collections.Counter(r["chapter"] for r in rows).most_common())}')

if __name__ == '__main__': main()
