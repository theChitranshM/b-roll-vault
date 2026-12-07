"""Tidy: free disk space without losing anything. PLAN → you review → APPLY → UNDO. Vault never deletes.
Rules (learned the hard way):
  • A file is offered for removal only if a byte-identical copy exists in the library (size match, then md5 — verified), or it is a
    byte-identical duplicate of another local file (the keeper stays).
  • "Apply" moves files into a dated folder in the Trash (~/.Trash/vault-clean-<time>/…) and writes a manifest, so Undo puts every file back.
  • Library files already uploaded can be made online-only (frees space, nothing lost) via ingest.evict_cmd.
  • Protected paths (editor sandboxes, app bundles, ~/Library, system) are never touched.
Config "tidy": {"roots": ["~/Downloads", "~/Movies", "~/Desktop"], "protect": ["~/Movies/Edits"], "min_mb": 50}"""
import os, sys, re, json, hashlib, shutil, sqlite3, threading, time, datetime as dt, collections, importlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.config import load
from core import ingest

CFG = load(); D = CFG['data']; T = CFG.get('tidy', {}); HOME = os.path.expanduser('~')
ROOTS = [os.path.expanduser(r) for r in T.get('roots', ['~/Downloads', '~/Movies', '~/Desktop'])]
PROTECT = [os.path.expanduser(p) for p in T.get('protect', ['~/Movies/Edits', '~/Library', '~/Applications', '/System', '/Applications'])]
MIN = int(T.get('min_mb', 50)) * 1_000_000; PLAN = os.path.join(D, 'tidy_plan.json'); TRASHLOG = os.path.join(D, 'trash'); os.makedirs(TRASHLOG, exist_ok=True)
JUNK_EXT = {'.dmg': 'installer', '.pkg': 'installer'}; DATALESS = 0x40000000

def protected(p):
    p = os.path.realpath(p)
    return any(p == q or p.startswith(q + os.sep) for q in (os.path.realpath(x) for x in PROTECT)) or '.app/' in p

def md5_file(p, limit=None):
    h = hashlib.md5()
    with open(p, 'rb') as f:
        n = 0
        for c in iter(lambda: f.read(1 << 22), b''):
            h.update(c); n += len(c)
            if limit and n >= limit: break
    return h.hexdigest()

def known_md5():
    """md5 → library item id, from import ledger + adapters' records."""
    m = {}
    if os.path.exists(ingest.LEDGER):
        for l in open(ingest.LEDGER):
            try: x = json.loads(l); m[x['md5']] = x.get('id') or x.get('inbox', '') if x.get('md5') else None
            except Exception: pass
    for a in CFG.get('adapters', []):
        mod = importlib.import_module(f"adapters.{a['type']}")
        if hasattr(mod, 'known_md5'): m.update(mod.known_md5(a))
    return {k: v for k, v in m.items() if k and v}

def scan(on_progress=None):
    db = sqlite3.connect(os.path.join(D, 'vault.db')); db.row_factory = sqlite3.Row
    lib = collections.defaultdict(list)
    for r in db.execute('select id, size, path, name from items'): lib[r['size']].append((r['id'], r['path']))
    md5s = known_md5(); plan = []; seen = collections.defaultdict(list); total = 0; scanned = 0
    for root in ROOTS:
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if not x.startswith('.')]
            if protected(d): dirs[:] = []; continue
            for f in files:
                p = os.path.join(d, f)
                try: st = os.stat(p)
                except OSError: continue
                scanned += 1; ext = os.path.splitext(f)[1].lower()
                if f == '.DS_Store' or st.st_flags & DATALESS: continue
                if st.st_size >= MIN or ext in JUNK_EXT and st.st_size > 5_000_000:
                    total += st.st_size; seen[st.st_size].append(p)
                    if on_progress: on_progress(scanned)
    # 1) copies already in the library
    n = 0; matched = set()
    for size, paths in seen.items():
        if size not in lib: continue
        for p in paths:
            n += 1; m = md5_file(p) if size < 4_000_000_000 else None
            hit = md5s.get(m) if m else None
            plan.append({'path': p, 'size': size, 'group': 'in-library', 'action': 'trash', 'keeper': (hit or lib[size][0][0]), 'verified': bool(hit), 'md5': m,
                         'why': 'byte-identical copy is in the library' if hit else f'same size as library item {lib[size][0][0]} (md5 not on record; press Verify)'})
            matched.add(p)
    # 2) byte-identical duplicates among local files
    for size, paths in seen.items():
        paths = [p for p in paths if p not in matched]
        if len(paths) < 2: continue
        by = collections.defaultdict(list)
        for p in paths: by[md5_file(p)].append(p)
        for m, ps in by.items():
            if len(ps) < 2: continue
            ps.sort(key=lambda x: (len(x), x)); keep = ps[0]
            for p in ps[1:]: plan.append({'path': p, 'size': size, 'group': 'duplicate', 'action': 'trash', 'keeper': keep, 'verified': True, 'md5': m, 'why': f'byte-identical to {os.path.basename(keep)}'})
    # 3) installers (review only: never auto)
    for size, paths in seen.items():
        for p in paths:
            if os.path.splitext(p)[1].lower() in JUNK_EXT and not any(x['path'] == p for x in plan):
                plan.append({'path': p, 'size': size, 'group': 'installer', 'action': 'trash', 'keeper': '', 'verified': False, 'md5': '', 'why': 'installer: reinstallable, check you no longer need it'})
    for i, x in enumerate(plan): x['n'] = i
    out = {'made': dt.datetime.now().isoformat(timespec='seconds'), 'scanned': scanned, 'roots': ROOTS, 'big_bytes': total, 'items': plan,
           'free_gb': round(shutil.disk_usage('/').free / 1e9, 1)}
    json.dump(out, open(PLAN, 'w')); return out

def load_plan(): return json.load(open(PLAN)) if os.path.exists(PLAN) else None

def verify(ns):
    """Confirm size-only matches by comparing md5 with the library copy (reads the cloud file, then evicts)."""
    plan = load_plan(); db = sqlite3.connect(os.path.join(D, 'vault.db')); done = 0
    for x in plan['items']:
        if x['n'] in ns and not x['verified'] and x['group'] == 'in-library':
            row = db.execute('select path from items where id=?', (x['keeper'],)).fetchone()
            if row and os.path.exists(row[0]) and os.path.getsize(row[0]) == x['size']:
                if md5_file(row[0]) == (x['md5'] or md5_file(x['path'])): x['verified'] = True; x['why'] = 'byte-identical copy is in the library (verified now)'; done += 1
    ingest.evict(); json.dump(plan, open(PLAN, 'w')); return done

def apply(ns, force_unverified=False):
    plan = load_plan(); ts = dt.datetime.now().strftime('%Y-%m-%d-%H%M%S'); base = os.path.join(HOME, '.Trash', f'vault-clean-{ts}'); moved = []; freed = 0; skipped = []
    for x in plan['items']:
        if x['n'] not in ns or x['action'] != 'trash': continue
        p = x['path']
        if protected(p) or not os.path.exists(p): skipped.append((p, 'protected or missing')); continue
        if not x['verified'] and not force_unverified: skipped.append((p, 'not verified')); continue
        rel = os.path.relpath(p, HOME) if p.startswith(HOME + os.sep) else p.lstrip('/')
        dst = os.path.join(base, rel); os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.move(p, dst); moved.append((p, dst, x['size'])); freed += x['size']
    if moved:
        with open(os.path.join(TRASHLOG, f'{ts}.tsv'), 'w') as f:
            for a, b, s in moved: f.write(f'{a}\t{b}\t{s}\n')
    return {'batch': ts, 'moved': len(moved), 'bytes': freed, 'skipped': skipped, 'trash': base}

def batches():
    out = []
    for f in sorted(os.listdir(TRASHLOG), reverse=True):
        if f.endswith('.tsv'):
            rows = [l.rstrip('\n').split('\t') for l in open(os.path.join(TRASHLOG, f))]
            out.append({'batch': f[:-4], 'files': len(rows), 'bytes': sum(int(r[2]) for r in rows), 'restorable': sum(os.path.exists(r[1]) for r in rows)})
    return out

def undo(batch):
    rows = [l.rstrip('\n').split('\t') for l in open(os.path.join(TRASHLOG, f'{batch}.tsv'))]; back = 0
    for a, b, s in rows:
        if os.path.exists(b) and not os.path.exists(a): os.makedirs(os.path.dirname(a), exist_ok=True); shutil.move(b, a); back += 1
    return {'restored': back, 'of': len(rows)}

def disk_report():
    """Where the space is (read-only): biggest folders under the roots + ~/Library/Caches."""
    out = []
    for r in ROOTS + [os.path.join(HOME, 'Library/Caches')]:
        if not os.path.isdir(r): continue
        for e in os.scandir(r):
            if e.name.startswith('.'): continue
            size = 0
            try:
                if e.is_dir(follow_symlinks=False):
                    for d, _, fs in os.walk(e.path):
                        for f in fs:
                            try: size += os.lstat(os.path.join(d, f)).st_size
                            except OSError: pass
                else: size = e.stat().st_size
            except OSError: continue
            if size > 200_000_000: out.append({'path': e.path, 'bytes': size})
    return sorted(out, key=lambda x: -x['bytes'])[:40]
