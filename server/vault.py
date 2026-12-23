"""Vault server: local search engine + tools over the B-roll library. Stdlib HTTP + SQLite FTS5 + numpy + on-device embeddings.
Run: ./vault (or python -I server/vault.py)   → http://localhost:8787
Never deletes anything. Export copies into ~/Movies/Vault/<project>/ (your editor's folder)."""
import time, json, os, glob, re, sqlite3, subprocess, threading, random, shutil, mimetypes, datetime as dt, collections, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import numpy as np

import sys, ctypes
if sys.platform == 'darwin':   # a background start may not fetch cloud-only files unless it says so; ffmpeg and the rest inherit this
    ctypes.CDLL(None).setiopolicy_np(3, 0, 2)   # IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES, process, ON
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # server/guard.py
import guard
from core.config import load as load_cfg
CFG = load_cfg(); A = CFG['root']; D = CFG['data']; W = f'{A}/web'
PHONE = next((os.path.expanduser(a['workdir']) for a in CFG.get('adapters', []) if a['type'] == 'phone_pipeline'), None)
R = PHONE or D
MOVIES = CFG['export_dir']; PORT = int(os.environ.get('VAULT_PORT', CFG.get('port', 8787)))
CHAPTER_ORDER = [c['name'] for c in CFG.get('chapters', [])]
PYTHON = sys.executable

def db():
    c = sqlite3.connect(f'{D}/vault.db', check_same_thread=False, timeout=60); c.row_factory = sqlite3.Row; return c
DB = db(); LOCK = threading.RLock()

class Index:
    def load(self):
        self.V = np.load(f'{D}/vectors.npy'); self.ids = json.load(open(f'{D}/vector_ids.json'))
        self.L = np.load(f'{D}/look.npy') if os.path.exists(f'{D}/look.npy') else None
        self.dups = collections.defaultdict(list)
        for r in DB.execute('select id, other, sim from dups'): self.dups[r['id']].append((r['other'], r['sim']))
        self.pos = {i: n for n, i in enumerate(self.ids)}
        self.items = {r['id']: dict(r) for r in DB.execute('select * from items')}
IDX = Index(); IDX.load()

class Embedder:  # one long-running on-device embedding process
    def __init__(self):
        self.p = subprocess.Popen([f'{A}/tools/embed'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.lock = threading.Lock(); self.cache = {}
    def __call__(self, text):
        text = re.sub(r'\s+', ' ', text).strip()
        if text in self.cache: return self.cache[text]
        with self.lock:
            self.p.stdin.write(text + '\n'); self.p.stdin.flush(); line = self.p.stdout.readline()
        v = np.array(line.split(), dtype=np.float32) if line.strip() else None
        if v is not None: v /= (np.linalg.norm(v) or 1)
        self.cache[text] = v; return v
EMB = Embedder(); EMB('warm up')
from core import ingest, autotag, filing, tidy, qgroups
MODEL = autotag.Model.load()
def _reload(): IDX.load(); load_user()
FILER = filing.make_filer(DB, LOCK, _reload)
def vision_known(): return autotag.load_vision()

# ---------- query understanding ----------
WORDS = {'vertical': ('orient', 'vertical'), 'portrait': ('orient', 'vertical'), 'horizontal': ('orient', 'horizontal'), 'landscape': ('orient', 'horizontal'),
         'night': ('light', 'night'), 'golden': ('light', 'golden'), 'sunset': ('light', 'golden'), 'daytime': ('light', 'day'),
         'photo': ('kind', 'Photos'), 'photos': ('kind', 'Photos'), 'picture': ('kind', 'Photos'), 'pictures': ('kind', 'Photos'),
         'video': ('kind', 'Videos'), 'videos': ('kind', 'Videos'), 'clip': ('kind', 'Videos'), 'clips': ('kind', 'Videos'),
         'me': ('me', 1), 'myself': ('me', 1), 'selfie': ('me', 1)}
SYN = {'coding': 'code laptop screen typing desk programming', 'code': 'laptop screen typing', 'programming': 'laptop screen code typing',
       'gym': 'workout fitness exercise', 'workout': 'gym fitness exercise', 'coffee': 'cafe espresso latte iced', 'cafe': 'coffee latte espresso',
       'robot': 'robotics hardware circuit board arduino', 'robots': 'robot robotics hardware', 'hackathon': 'event team laptops badge stage',
       'party': 'club night out friends dance', 'friends': 'friend group people',
       'home': 'living room kitchen bedroom', 'drive': 'driving car road', 'driving': 'car road highway', 'food': 'eating restaurant meal dish',
       'study': 'studying books library campus', 'campus': 'university study', 'work': 'office desk laptop', 'office': 'desk work laptop',
       'travel': 'airport flight city trip', 'flight': 'airport plane', 'sunset': 'golden sky evening', 'rain': 'rainy wet weather',
       'snow': 'winter snowy', 'concert': 'stage music crowd', 'setup': 'desk monitor keyboard', 'build': 'building hardware making',
       'graduation': 'gown convocation diploma', 'family': 'mom dad parents home', 'festival': 'diwali holi celebration'}
SYN.update(CFG.get('synonyms', {}))   # your own words → what to also look for, e.g. {"home town": "street temple market"}
def parse(q):
    f = {}; rest = []
    q = ' '.join([q] + [SYN[t] for t in re.findall(r'\w+', q.lower()) if t in SYN])
    for t in re.findall(r"[\w'-]+", q.lower()):
        if re.fullmatch(r'(20[0-3]\d|201\d)', t): f.setdefault('years', []).append(t)
        elif t in WORDS: f[WORDS[t][0]] = WORDS[t][1]; rest.append(t) if t in ('night', 'golden', 'sunset') else None
        else: rest.append(t)
    return f, ' '.join(rest)

def filtered(p):
    out = []
    yf, yt = p.get('year_from'), p.get('year_to')
    for it in IDX.items.values():
        if p.get('kind') and it['kind'] != p['kind']: continue
        if p.get('chapter') and it['chapter'] != p['chapter']: continue
        if p.get('category') and it['category'] != p['category']: continue
        if p.get('sub') and it['sub'] != p['sub']: continue
        if p.get('years') and it['year'] not in p['years']: continue
        if yf and it['year'] < yf: continue
        if yt and it['year'] > yt: continue
        if p.get('light') and it['light'] != p['light']: continue
        if p.get('orient') and it['orient'] != p['orient']: continue
        if p.get('me') in (1, '1', 'true') and not it['me']: continue
        if p.get('quality') and it['quality'] != p['quality']: continue
        if p.get('place') and p['place'].lower() not in f"{it['place']} {it['area']}".lower(): continue
        if p.get('dur_min') and it['dur'] < float(p['dur_min']): continue
        if p.get('dur_max') and it['dur'] > float(p['dur_max']): continue
        if p.get('unused') in ('1', 1, 'true') and (it['used'] or USED.get(it['id'])): continue
        if p.get('month') and it['month'] != p['month']: continue
        out.append(it['id'])
    return out

def fts_scores(text, pool):
    if not text.strip(): return {}
    toks = [t for t in re.findall(r'\w+', text.lower()) if len(t) > 1]
    if not toks: return {}
    q = ' OR '.join(f'"{t}"*' for t in toks)
    try: rows = DB.execute('select id, bm25(fts) s from fts where fts match ? order by s limit 3000', (q,)).fetchall()
    except sqlite3.OperationalError: return {}
    if not rows: return {}
    best = -min(r['s'] for r in rows) or 1
    return {r['id']: (-r['s']) / best for r in rows if r['id'] in pool}

def search(p, limit=120, offset=0, exclude=()):
    q = (p.get('q') or '').strip(); f, text = parse(q)
    for k, v in f.items(): p.setdefault(k, v)
    pool = set(filtered(p)) - set(exclude)
    if not text and not q:
        ids = sorted(pool, key=lambda i: IDX.items[i]['date'], reverse=p.get('sort') != 'oldest')
        if p.get('sort') == 'random': ids = random.sample(list(pool), min(len(pool), limit + offset))
        return ids[offset:offset + limit], len(ids)
    kw = fts_scores(text or q, pool)
    v = EMB(q); sem = {}   # meaning from the user's own words; synonyms only widen the keyword side
    if v is not None:
        idx = np.fromiter((IDX.pos[i] for i in pool), dtype=np.int64); sims = IDX.V[idx] @ v
        sem = dict(zip((IDX.ids[j] for j in idx), sims.tolist()))
    score = {}
    for i in pool:
        s = 0.62 * max(0.0, (sem.get(i, 0) - 0.2) / 0.6) + 0.38 * kw.get(i, 0)
        it = IDX.items[i]
        if it['quality'] == 'good': s += 0.03
        if it['quality'] == 'poor': s -= 0.05
        if NOTES.get(i, {}).get('liked'): s += 0.05
        score[i] = s
    ids = sorted(score, key=score.get, reverse=True)
    ids = [i for i in ids if score[i] > 0.12] or ids[:50]
    return ids[offset:offset + limit], len(ids)

def similar(iid, n=24, pool=None, mode='meaning'):
    if iid not in IDX.pos: return []
    M = IDX.L if mode == 'look' and IDX.L is not None else IDX.V
    if not M[IDX.pos[iid]].any(): return []
    sims = M @ M[IDX.pos[iid]]
    order = np.argsort(-sims)[: n * 4]
    out = [IDX.ids[j] for j in order if IDX.ids[j] != iid and (pool is None or IDX.ids[j] in pool)]
    return out[:n]

# ---------- user state ----------
def load_user():
    global USED, NOTES
    USED = collections.defaultdict(list); NOTES = {}
    for r in DB.execute('select * from used'): USED[r['id']].append(r['project'])
    for r in DB.execute('select * from notes'): NOTES[r['id']] = dict(r)
load_user()

def card(i):
    it = IDX.items[i]
    return {k: it[k] for k in ('id', 'kind', 'shot', 'chapter', 'category', 'sub', 'year', 'date', 'light', 'orient', 'dur', 'me', 'faces', 'place', 'quality')} | \
           {'used': bool(it['used'] or USED.get(i)), 'liked': bool(NOTES.get(i, {}).get('liked'))}

# ---------- features ----------
def kit_match(lines, per=6, orient=None, unused=True):
    out, taken = [], set()
    pool_p = {'orient': orient} if orient else {}
    if unused: pool_p['unused'] = 1
    for line in [l.strip() for l in lines if l.strip()]:
        ids, _ = search(dict(pool_p, q=line), limit=per * 3, exclude=taken)
        pick = ids[:per]; taken |= set(pick[:1])
        out.append({'line': line, 'items': [card(i) for i in pick]})
    return out

def arc(chapters, per=6):
    res = []
    for ch in chapters:
        ids = [i for i, it in IDX.items.items() if it['chapter'] == ch]
        def rank(i):
            it = IDX.items[i]
            return (it['quality'] == 'good') * 2 + it['me'] + (it['quality'] != 'poor') + random.random() * 0.8
        ids.sort(key=rank, reverse=True)
        chosen, months = [], set()
        for i in ids:   # variety: spread across months
            m = IDX.items[i]['month']
            if m in months and len(chosen) < per // 2: continue
            chosen.append(i); months.add(m)
            if len(chosen) >= per: break
        res.append({'chapter': ch, 'count': len(ids), 'items': [card(i) for i in chosen]})
    return res

def stats():
    its = list(IDX.items.values()); C = collections.Counter
    vids = [i for i in its if i['kind'] == 'Videos']
    by_place = C(re.split(r',\s*', i['place'])[0] for i in its if i['place'])
    days = C(i['date'][:10] for i in its)
    return {'total': len(its), 'videos': len(vids), 'photos': len(its) - len(vids), 'hours': round(sum(i['dur'] for i in vids) / 3600, 1),
            'gb': round(sum(i['size'] for i in its) / 1e9, 1), 'me': sum(i['me'] for i in its),
            'years': sorted(C(i['year'] for i in its).items()), 'chapters': C(i['chapter'] for i in its).most_common(),
            'categories': C(i['category'] for i in its).most_common(), 'places': by_place.most_common(15),
            'light': C(i['light'] for i in its if i['light']).most_common(), 'tod': C(i['tod'] for i in its if i['tod']).most_common(),
            'busiest_days': days.most_common(8), 'first': min(i['date'] for i in its)[:10], 'last': max(i['date'] for i in its)[:10],
            'subs': C(f"{i['category']}/{i['sub']}" for i in its).most_common(10)}

def timeline():
    t = collections.defaultdict(collections.Counter)
    for it in IDX.items.values(): t[it['month']][it['chapter']] += 1
    return [{'month': m, 'chapters': dict(c), 'total': sum(c.values())} for m, c in sorted(t.items()) if m[:4].isdigit() and m[:4] < '2100']

def facets():
    C = collections.Counter
    its = IDX.items.values()
    return {'chapters': [c for c in CHAPTER_ORDER if any(i['chapter'] == c for i in its)], 'categories': C(i['category'] for i in its).most_common(),
            'years': sorted({i['year'] for i in its if i['year'].isdigit() and i['year'] < '2100'}), 'light': C(i['light'] for i in its if i['light']).most_common(),
            'places': [p for p, _ in C(re.split(r',\s*', i['place'])[0] for i in its if i['place']).most_common(40)]}

EXPORTS = {}
def export(ids, project):
    proj = re.sub(r'[^\w\- ]', '', project or 'vault-export').strip() or 'vault-export'
    dest = f'{MOVIES}/{proj}'; os.makedirs(dest, exist_ok=True)
    job = f'{proj}-{dt.datetime.now():%H%M%S}'; EXPORTS[job] = {'total': len(ids), 'done': 0, 'dest': dest, 'errors': []}
    def run():
        for i in ids:
            it = IDX.items[i]
            try:
                out = f"{dest}/{it['name']}"
                if not os.path.exists(out): shutil.copy2(it['path'], out)
                with LOCK: DB.execute('insert or ignore into used values (?,?,?)', (i, proj, dt.datetime.now().isoformat())); DB.commit()
                USED[i].append(proj)
            except Exception as e: EXPORTS[job]['errors'].append(f'{i}: {e}')
            EXPORTS[job]['done'] += 1
    threading.Thread(target=run, daemon=True).start()
    return job

def ai_meter():
    total = len(IDX.items); how = {}   # from the filing ledger: a rebuild rewrites the notes, so they can't be the count
    if os.path.exists(f'{D}/ledger.jsonl'):
        for l in open(f'{D}/ledger.jsonl'):
            x = json.loads(l)
            if x.get('id') in IDX.items and x.get('how'): how[x['id']] = x['how']
    auto, rule, human = (sum(h.startswith(k) for h in how.values()) for k in ('auto', 'rule', 'you'))
    ev = json.load(open(f'{D}/autotag_eval.json')) if os.path.exists(f'{D}/autotag_eval.json') else None
    q = ingest.load_queue()
    vids = DB.execute("select count(*) from items where kind='Videos'").fetchone()[0]
    return {'total': total, 'auto': auto, 'rule': rule, 'human': human, 'ai': total - auto - human - rule, 'queue': len(q), 'eval': ev,
            'model': json.load(open(autotag.META)) if os.path.exists(autotag.META) else None,
            'tokens_per_video_est': 2000, 'tokens_per_photo_est': 300,
            'ai_tokens_est': vids * 2000 + (total - vids) * 300, 'saved_tokens_est': (auto + human) * 1200}

def confirm_queue(key, folder, chapter=None, how='you'):
    q = ingest.load_queue(); it = next((x for x in q if x['key'] == key), None)
    if not it: return {'error': 'not in queue'}
    rec = json.load(open(f'{D}/qrec_{key}.json')); rec['path'] = it['path']
    cat = folder.split('/')[0]
    row = FILER(rec, {'folder': folder, 'chapter': chapter or it.get('chapter') or '', 'how': how, 'conf': None})
    with open(autotag.CORR, 'a') as f: f.write(json.dumps({'id': row['id'], 'folder': folder, 'category': cat, 'chapter': row['chapter']}) + '\n')
    ingest.ledger_add(src=it['path'], state='filed', id=row['id'], how=how)
    ingest.save_queue([x for x in q if x['key'] != key]); return {'id': row['id']}

def confirm_group(keys, folder, chapter=None, how='you'):
    """File every queued item in `keys` under one folder; each one also teaches the model (same logic as a single confirm)."""
    ids = []; missing = []
    for k in keys:
        r = confirm_queue(k, folder, chapter, how)
        if 'error' in r: missing.append(k)
        else: ids.append(r['id'])
    return {'filed': len(ids), 'ids': ids, 'missing': missing}

def not_broll(keys):
    """Finished edits, screenshots, anything private: out of the queue and never in the library. A video moves to <inbox>/_not-broll,
    a photo stays only in its backup, and the previews and text read from it are removed."""
    n = 0
    for k in keys:
        q = ingest.load_queue(); it = next((x for x in q if x['key'] == k), None)
        if not it: continue
        if not it.get('keep_source') and os.path.exists(it['path']):
            os.makedirs(f'{ingest.INBOX}/_not-broll', exist_ok=True); shutil.move(it['path'], f"{ingest.INBOX}/_not-broll/{os.path.basename(it['path'])}")
        ingest.ledger_add(src=it['path'], state='unusable', how='not b-roll')
        for f in [f'{D}/qrec_{k}.json', f'{ingest.QT}/{k}.jpg'] + glob.glob(f'{ingest.FR}/{k}_*.jpg'):
            if os.path.exists(f): os.remove(f)
        ingest.save_queue([x for x in q if x['key'] != k]); n += 1
    return {'set_aside': n}

def _look_vec(it):
    try:
        v = json.load(open(f"{D}/qrec_{it['key']}.json")).get('vision', {}).get('print') or []
        return np.array(v, dtype=np.float32) if len(v) == 768 else None
    except Exception: return None

def queue_view(split=()):
    q = ingest.load_queue()
    return {'items': q, 'groups': qgroups.build(q, _look_vec, CFG.get('ingest', {}).get('group_sim', 0.8), split),
            'folders': sorted({f"{x['category']}/{x['sub']}" for x in IDX.items.values()})}

OPS = {}
def run_op(name):
    cmds = {'rebuild-index': [PYTHON, '-m', 'core.build'], 'rebuild-fast': [PYTHON, '-m', 'core.build', '--no-thumbs', '--no-vision']}
    cmds |= {k: [os.path.expanduser(a) for a in v] for k, v in CFG.get('ops', {}).items()}   # your own scripts, from config.json
    if name not in cmds: return None
    log = f'{D}/op_{name}.log'
    p = subprocess.Popen(cmds[name], stdout=open(log, 'w'), stderr=subprocess.STDOUT, cwd=A if name.startswith('rebuild') else R)
    OPS[name] = {'pid': p.pid, 'log': log, 'started': dt.datetime.now().isoformat(timespec='seconds')}
    def wait():
        p.wait(); OPS[name]['exit'] = p.returncode
        if name.startswith('rebuild'): IDX.load(); load_user()
    threading.Thread(target=wait, daemon=True).start()
    return OPS[name]

def ops_status():
    inbox = os.path.join(CFG['library'], '00_INBOX')
    tail = lambda p, n=6: open(p).read().splitlines()[-n:] if os.path.exists(p) else []
    reviews = sorted(f for f in os.listdir(f'{R}/review') if f.endswith('.html')) if PHONE and os.path.isdir(f'{R}/review') else []
    nows = sorted((f for f in os.listdir(R) if re.fullmatch(r'now\d+\.json', f)), key=lambda f: int(re.findall(r'\d+', f)[0])) if PHONE else []
    phone = {}
    if nows:
        L = json.load(open(f'{R}/{nows[-1]}')); phone = {'listing': nows[-1], 'items': len(L), 'gb': round(sum(r['size'] for r in L) / 1e9, 1)}
    return {'inbox': [f for f in os.listdir(inbox) if not f.startswith('.')] if os.path.isdir(inbox) else [],
            'thumbs': len(os.listdir(f'{D}/thumbs')), 'items': len(IDX.items), 'phone': phone,
            'delete_log': tail(f'{R}/deleted/LOG.md', 12) if PHONE else [], 'reviews': reviews, 'ops': OPS, 'phone_enabled': bool(PHONE),
            'thumb_log': tail(f'{D}/op_rebuild-index.log', 2), 'library': CFG['library'], 'rules': [
                'Never delete without a verified copy.', 'Always show a preview list before any delete.',
                'Pairs are one item (Live Photo halves, edited + original).', 'USB cannot delete edited photos: use the on-phone Shortcut.',
                'Items that refuse export (-9934) are flagged, never deleted.', 'Re-list the phone after every delete to prove it.']}

# ---------- Phone sync: list → back up → ingest → refresh → plan (copies only, nothing is ever deleted) ----------
SYNC = {}; SYNC_LOCK = threading.Lock()
STEPS = ['List the phone', 'Back up new items', 'Read and tag them (on-device, no AI)', 'Refresh the index', 'Update the phone plan']
def _phone_opts(): return next((a for a in CFG.get('adapters', []) if a['type'] == 'phone_pipeline'), None)

def refused_status():
    ph = _phone_opts()
    if not ph: return []
    from adapters import phone_pipeline as pp
    wd = [os.path.expanduser(w) for w in CFG.get('ingest', {}).get('watch', [])]
    got = {os.path.splitext(f)[0].split('__')[-1].lower() for w in wd if os.path.isdir(w) for f in os.listdir(w)}
    led = {os.path.splitext(os.path.basename(k))[0].split('__')[-1].lower() for k in ingest.ledger()}
    out = []
    for x in sorted(pp.refused_items(ph), key=lambda x: x['date'], reverse=True):
        st = os.path.splitext(x['name'])[0].lower()
        out.append(dict(x, arrived=st in got or st in led))
    return out

def watch_ingest():
    """Anything dropped into a watch folder (e.g. AirDrop): verified copy into the inbox, then tag/file/queue."""
    for src in ingest.sources():
        if src['type'] == 'folder' and src['new']:
            ingest.wait(ingest.import_source(src['path']))
    return ingest.wait(ingest.process_inbox(FILER, MODEL, vision_known()))

def _tagged():
    led = ingest.ledger(); q = {x['path'] for x in ingest.load_queue()}
    return lambda p: p in q or led.get(p, {}).get('state') in ('filed', 'unusable')

def _waiting():   # synced photos that still need tagging
    ph = _phone_opts(); from adapters import phone_pipeline as pp
    return pp.to_tag(ph, _tagged()) if ph else []

def phone_sync():
    ph = _phone_opts(); stop = lambda: bool(SYNC.get('stop'))
    SYNC.clear(); SYNC.update(running=True, started=dt.datetime.now().isoformat(timespec='seconds'), steps=[{'name': n, 'status': 'waiting', 'detail': ''} for n in STEPS], done=0, total=0, errors=[])
    from adapters import phone_pipeline as pp
    def step(i, status, detail=''): SYNC['steps'][i].update(status=status, detail=detail)
    cur = 0
    try:
        if not ph: raise RuntimeError('No phone adapter configured')
        step(0, 'running'); lst = pp.list_phone(ph, lambda m: step(0, 'running', m), stop)
        L = json.load(open(f"{R}/{lst}")); new = pp.classify_new(ph, L); nn = len(new['photos']) + len(new['videos']) + len(new['live'])
        SYNC['new'] = {k: len(v) for k, v in new.items()}; SYNC['total'] = nn
        step(0, 'done', f"{len(L):,} items on the phone, {nn} new" + (f", {len(new['waiting_airdrop'])} waiting for AirDrop" if new['waiting_airdrop'] else ''))
        cur = 1
        if nn:
            step(1, 'running'); res = pp.backup(ph, new, lambda m: step(1, 'running', m), lambda n: SYNC.__setitem__('done', n), stop=stop)
            step(1, 'done' if not res['refused'] else 'attention', f"{res['photos']} photos, {res['videos']} videos, {res['live']} live halves copied ({res['bytes'] / 1e9:.1f} GB, size-verified)" + (f"; {len(res['refused'])} refused by the phone: AirDrop them" if res['refused'] else ''))
        else: step(1, 'skipped', 'Nothing new to copy')
        if stop(): raise pp.Stopped('Stopped. Press Sync to continue.')
        cur = 2; step(2, 'running')
        extra = pp.to_tag(ph, _tagged())   # this run's photos, plus any that didn't get tagged last time
        for w in [os.path.expanduser(x) for x in CFG.get('ingest', {}).get('watch', [])]:
            if os.path.isdir(w) and any(True for _ in ingest.media_files(w)): step(2, 'running', 'AirDrop folder…'); st = ingest.import_source(w); ingest.wait(st)
        q0 = len(ingest.load_queue()); st = ingest.wait(ingest.process_inbox(FILER, MODEL, vision_known(), extra=extra)); q1_ = len(ingest.load_queue()); pp.to_tag(ph, _tagged(), save=True)
        SYNC['errors'] += st['errors'][:20]
        step(2, 'done' if not st['errors'] else 'attention', f"{st['total']} items read; {q1_ - q0} need your click in the review queue" + (f"; {len(st['errors'])} problems" if st['errors'] else ''))
        if stop(): raise pp.Stopped('Stopped. Press Sync to continue.')
        cur = 3; step(3, 'running')
        subprocess.run([PYTHON, '-m', 'core.build', '--no-thumbs', '--no-vision'], cwd=A, capture_output=True); _reload(); step(3, 'done', f'{len(IDX.items):,} items searchable')
        cur = 4; step(4, 'running'); pl = pp.phone_plan(ph, _find) or {}
        json.dump({k: v for k, v in pl.items() if k not in ('safe', 'pairs')} | {'safe_count': len(pl.get('safe', []))}, open(f'{D}/phone_plan.json', 'w'))
        step(4, 'done', f"{len(pl.get('safe', []))} old videos could come off if you say so (nothing is removed by a sync)")
    except pp.Stopped as e:
        SYNC['steps'][cur].update(status='stopped', detail=str(e)); SYNC['stopped'] = True
    except Exception as e:
        SYNC['steps'][cur].update(status='failed', detail=str(e)); SYNC['errors'].append(str(e))
    finally:
        try:
            if ph and pp.phone_connected(ph): pp.stop_srv(ph)
        except Exception: pass
        SYNC['running'] = False; SYNC_LOCK.release()

REMOVE = {}
def _find(name):   # library file name → where it is now
    return BY_NAME().get(name)
def BY_NAME():
    if getattr(IDX, 'named', None) is None or IDX.named[0] is not IDX.items: IDX.named = (IDX.items, {os.path.basename(x['path']): x['path'] for x in IDX.items.values()})
    return IDX.named[1]

def old_videos():
    ph = _phone_opts()
    if not ph: return {'error': 'no phone adapter configured'}
    from adapters import phone_pipeline as pp
    pl = pp.phone_plan(ph, _find)
    if not pl: return {'error': 'No phone listing yet. Plug it in and press Sync.'}
    return dict(pl, pairs=len(pl['pairs']), job=dict(REMOVE))

def remove_from_phone(rows):
    ph = _phone_opts(); from adapters import phone_pipeline as pp
    REMOVE.clear(); REMOVE.update(running=True, detail='Starting…')
    try:
        REMOVE.update(pp.remove(ph, rows, _find, f"ticked {len(rows)} videos on the Phone page {dt.datetime.now().isoformat(timespec='minutes')}", lambda m: REMOVE.update(detail=m)), detail='Done')
    except Exception as e: REMOVE.update(error=str(e), detail='Stopped')
    finally:
        try:
            if pp.phone_connected(ph): pp.stop_srv(ph)
        except Exception: pass
        REMOVE['running'] = False; SYNC_LOCK.release()

def watcher():
    """Every minute: if files appeared in a watch folder (AirDrop) and nothing else is running, ingest them."""
    while True:
        time.sleep(60)
        try:
            if SYNC.get('running') or any(j['running'] for j in ingest.JOBS.values()): continue
            if any(s['type'] == 'folder' and s['new'] for s in ingest.sources()):
                if SYNC_LOCK.acquire(blocking=False):
                    try: watch_ingest(); _reload()
                    finally: SYNC_LOCK.release()
        except Exception: pass

# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype='application/json'):
        if not isinstance(body, (bytes, bytearray)): body = json.dumps(body).encode()
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'max-age=86400' if ctype.startswith('image/') else 'no-store')   # page + API fresh, thumbnails cached
        self.end_headers(); self.wfile.write(body)
    def body(self):
        n = int(self.headers.get('Content-Length') or 0); return json.loads(self.rfile.read(n) or b'{}')
    def refused(self, method, path):
        why = guard.check(method, path, self.headers, PORT)
        if why: self.send(403, {'error': f'refused ({why})'})
        return why
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}; path = u.path
        if self.refused('GET', path): return
        try:
            if path in ('/', '/index.html'): return self.file(f'{W}/index.html')
            if path.startswith('/web/'): return self.file(guard.inside(W, urllib.parse.unquote(path[5:])))
            if path.startswith('/thumb/'):
                f = guard.inside(f'{D}/thumbs', urllib.parse.unquote(path[7:]) + '.jpg')
                if f and os.path.exists(f): return self.file(f)
                return self.send(200, b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 16"><rect width="9" height="16" fill="#8883"/></svg>', 'image/svg+xml')
            if path.startswith('/review/'): return self.file(f'{R}/review/{os.path.basename(path)}')
            if path.startswith('/media/'): return self.media(IDX.items[path[7:]]['path'])
            if path == '/api/search':
                lim, off = int(p.pop('limit', 120)), int(p.pop('offset', 0))
                ids, total = search(dict(p), lim, off); return self.send(200, {'total': total, 'items': [card(i) for i in ids]})
            if path.startswith('/api/item/'):
                i = path[10:]; it = dict(IDX.items[i])
                day = sorted((j for j, x in IDX.items.items() if x['date'][:10] == it['date'][:10] and j != i), key=lambda j: IDX.items[j]['date'])
                it.update(used_in=USED.get(i, []) + ([it['used']] if it['used'] else []), note=NOTES.get(i, {}).get('note', ''),
                          liked=bool(NOTES.get(i, {}).get('liked')), similar=[card(j) for j in similar(i, 18)], same_day=[card(j) for j in day[:40]],
                          looks_like=[card(j) for j in similar(i, 18, mode='look')], dups=[card(j) for j, _ in sorted(IDX.dups.get(i, []), key=lambda x: -x[1])[:12] if j in IDX.items],
                          bins=[r['name'] for r in DB.execute('select name from bins where id=?', (i,))])
                return self.send(200, it)
            if path == '/api/facets': return self.send(200, facets())
            if path == '/api/config':
                return self.send(200, {k: CFG.get(k) for k in ('name', 'tagline', 'accent', 'examples')} | {'chapters': [{'name': c['name'], 'color': c.get('color', '#94a3b8')} for c in CFG.get('chapters', [])],
                                      'me': any(a.get('me_tag') for a in CFG.get('adapters', [])), 'phone': bool(PHONE), 'ops': list(CFG.get('ops', {})), 'library': CFG['library']})
            if path == '/api/dups':
                seen, groups = set(), []
                for i in sorted(IDX.dups, key=lambda i: IDX.items.get(i, {}).get('date', '')):
                    if i in seen or i not in IDX.items: continue
                    g = [i] + [j for j, _ in IDX.dups[i] if j not in seen and j in IDX.items]
                    if len(g) > 1: seen.update(g); groups.append([card(j) for j in g])
                return self.send(200, {'groups': groups[:300], 'total': len(groups)})
            if path == '/api/stats': return self.send(200, stats())
            if path == '/api/timeline': return self.send(200, timeline())
            if path == '/api/onthisday':
                md = p.get('md') or dt.date.today().strftime('%m-%d')
                ids = sorted((i for i, x in IDX.items.items() if x['date'][5:10] == md), key=lambda i: IDX.items[i]['date'])
                return self.send(200, {'md': md, 'items': [card(i) for i in ids]})
            if path == '/api/places':
                pts = [{'id': i, 'lat': x['lat'], 'lon': x['lon'], 'shot': x['shot'], 'year': x['year']} for i, x in IDX.items.items() if x['lat'] is not None]
                return self.send(200, {'points': pts, 'places': stats()['places']})
            if path == '/api/bins':
                return self.send(200, [dict(r) for r in DB.execute('select name, count(*) n from bins group by name order by max(added) desc')])
            if path.startswith('/api/bins/'):
                name = urllib.parse.unquote(path[10:])
                return self.send(200, {'name': name, 'items': [card(r['id']) for r in DB.execute('select id from bins where name=? order by added', (name,)) if r['id'] in IDX.items]})
            if path == '/api/ops': return self.send(200, ops_status())
            if path == '/api/ingest/sources': return self.send(200, ingest.sources())
            if path == '/api/ingest/jobs': return self.send(200, list(ingest.JOBS.values()))
            if path == '/api/queue': return self.send(200, queue_view([k for k in p.get('split', '').split(',') if k]))
            if path.startswith('/qthumb/'):
                f = f"{D}/qthumbs/{path[8:]}.jpg"
                return self.file(f) if os.path.exists(f) else self.send(404, {'error': 'missing'})
            if path == '/api/ai': return self.send(200, ai_meter())
            if path == '/api/tidy/plan': return self.send(200, tidy.load_plan() or {})
            if path == '/api/tidy/batches': return self.send(200, tidy.batches())
            if path == '/api/tidy/disk':
                f = f'{D}/disk_report.json'; fresh = os.path.exists(f) and time.time() - os.path.getmtime(f) < 600
                running = 'disk' in ingest.JOBS and ingest.JOBS['disk']['running']
                if not fresh and not running:
                    ingest.job('disk', 0, lambda st: json.dump(tidy.disk_report(), open(f, 'w')))
                data = json.load(open(f)) if os.path.exists(f) else []
                return self.send(200, {'folders': data, 'free_gb': round(shutil.disk_usage('/').free / 1e9, 1), 'pending': not fresh})
            if path == '/api/phone/plan':
                return self.send(200, old_videos())
            if path == '/api/phone/dates':
                ph = next((a for a in CFG.get('adapters', []) if a['type'] == 'phone_pipeline'), None)
                if not ph: return self.send(200, {'error': 'no phone adapter configured'})
                from adapters import phone_pipeline as pp
                return self.send(200, pp.phone_dates(ph) or {'error': 'no phone listing yet'})
            if path == '/api/phone/sync': return self.send(200, dict(SYNC, refused=refused_status()))
            if path == '/api/phone/items':
                ph = next((a for a in CFG.get('adapters', []) if a['type'] == 'phone_pipeline'), None)
                if not ph: return self.send(200, {'error': 'no phone adapter configured'})
                from adapters import phone_pipeline as pp
                return self.send(200, pp.phone_items(ph, p.get('sort', 'taken'), p.get('late') == '1', int(p.get('limit', 300)), int(p.get('offset', 0))))
            if path.startswith('/api/export/'): return self.send(200, EXPORTS.get(path[12:], {}))
            if path.startswith('/api/reveal/'): subprocess.run(['open', '-R', IDX.items[path[12:]]['path']]); return self.send(200, {'ok': 1})
            if path.startswith('/api/open/'): subprocess.run(['open', IDX.items[path[10:]]['path']]); return self.send(200, {'ok': 1})
            return self.send(404, {'error': 'not found'})
        except KeyError: return self.send(404, {'error': 'unknown id'})
        except Exception as e: return self.send(500, {'error': str(e)})
    def do_POST(self):
        global MODEL
        path = urllib.parse.urlparse(self.path).path
        if self.refused('POST', path): return
        b = self.body()
        try:
            if path == '/api/kit': return self.send(200, kit_match(b.get('lines', []), int(b.get('per', 6)), b.get('orient') or None, b.get('unused', True)))
            if path == '/api/arc': return self.send(200, arc(b.get('chapters') or CHAPTER_ORDER, int(b.get('per', 6))))
            if path == '/api/bins/add':
                with LOCK:
                    for i in b.get('ids') or [b.get('id')]: DB.execute('insert or ignore into bins values (?,?,?)', (b['name'], i, dt.datetime.now().isoformat()))
                    DB.commit()
                return self.send(200, {'ok': 1})
            if path == '/api/bins/remove':
                with LOCK: DB.execute('delete from bins where name=? and id=?', (b['name'], b['id'])); DB.commit()   # removes from a bin only, never a file
                return self.send(200, {'ok': 1})
            if path == '/api/used':
                with LOCK: DB.execute('insert or ignore into used values (?,?,?)', (b['id'], b.get('project', 'manual'), dt.datetime.now().isoformat())); DB.commit()
                USED[b['id']].append(b.get('project', 'manual')); return self.send(200, {'ok': 1})
            if path == '/api/note':
                with LOCK:
                    DB.execute('insert into notes (id, note, liked) values (?,?,?) on conflict(id) do update set note=coalesce(excluded.note, note), liked=excluded.liked',
                               (b['id'], b.get('note'), int(bool(b.get('liked'))))); DB.commit()
                load_user(); return self.send(200, {'ok': 1})
            if path == '/api/export': return self.send(200, {'job': export(b['ids'], b.get('project'))})
            if path == '/api/shotlist':
                rows = [IDX.items[i] for i in b['ids']]
                md = '\n'.join(f"{n+1}. {r['id']} — {r['shot']} ({r['year']}, {r['kind'][:-1].lower()}{', %.0fs' % r['dur'] if r['dur'] else ''}) {r['drive']}" for n, r in enumerate(rows))
                return self.send(200, {'markdown': md})
            if path.startswith('/api/ops/'): return self.send(200, run_op(path[9:]) or {'error': 'unknown op'})
            if path == '/api/phone/sync':
                if not _phone_opts(): return self.send(200, {'error': 'no phone adapter configured'})
                if not SYNC_LOCK.acquire(blocking=False): return self.send(200, {'error': 'already running'})
                threading.Thread(target=phone_sync, daemon=True).start(); return self.send(200, {'started': True})
            if path in ('/api/phone/keep', '/api/phone/remove'):
                pl = old_videos(); keys = set(b.get('keys') or []); rows = [r for r in pl.get('safe', []) if r['key'] in keys]
                if not rows or len(rows) != len(keys): return self.send(409, {'error': 'That list is out of date. Look again and tick them once more.'})
                if path.endswith('keep'):
                    from adapters import phone_pipeline as pp
                    return self.send(200, {'kept': pp.keep(_phone_opts(), rows)})
                if b.get('count') != len(rows): return self.send(409, {'error': 'The number you confirmed does not match the list.'})
                if not SYNC_LOCK.acquire(blocking=False): return self.send(200, {'error': 'Busy with a sync. Try again when it is done.'})
                threading.Thread(target=remove_from_phone, args=(rows,), daemon=True).start(); return self.send(200, {'started': True})
            if path == '/api/phone/stop':
                if SYNC.get('running'): SYNC['stop'] = True
                return self.send(200, {'stopping': bool(SYNC.get('running'))})
            if path == '/api/phone/airdrop-open':
                w = os.path.expanduser((CFG.get('ingest', {}).get('watch') or ['~/Downloads/AirDrop-phone'])[0]); os.makedirs(w, exist_ok=True)
                subprocess.run(['open', w]); return self.send(200, {'folder': w})
            if path == '/api/ingest/import':
                return self.send(200, ingest.import_source(b['path'], on_done=lambda: ingest.process_inbox(FILER, MODEL, vision_known())))
            if path == '/api/ingest/process': return self.send(200, ingest.process_inbox(FILER, MODEL, vision_known(), on_done=_reload, extra=_waiting()))
            if path == '/api/queue/confirm': return self.send(200, confirm_queue(b['key'], b['folder'], b.get('chapter')))
            if path == '/api/queue/confirm-group': return self.send(200, confirm_group(b['keys'], b['folder'], b.get('chapter'), 'agent' if b.get('how') == 'agent' else 'you'))
            if path == '/api/queue/not-broll': return self.send(200, not_broll(b['keys']))
            if path == '/api/queue/rescore': return self.send(200, ingest.rescore(FILER, MODEL, vision_known()))
            if path == '/api/queue/accept-all':   # file every queued item under its top suggestion (still logged as a human decision)
                n = 0
                for it in ingest.load_queue():
                    if it.get('suggest'): confirm_queue(it['key'], it['suggest'][0]['folder'], it.get('chapter')); n += 1
                return self.send(200, {'filed': n})
            if path == '/api/queue/unusable':
                q = ingest.load_queue(); it = next((x for x in q if x['key'] == b['key']), None)
                if it and os.path.exists(it['path']):
                    os.makedirs(f'{ingest.INBOX}/_unusable', exist_ok=True); (shutil.copy2 if it.get('keep_source') else shutil.move)(it['path'], f"{ingest.INBOX}/_unusable/{os.path.basename(it['path'])}")   # moved, never deleted
                ingest.save_queue([x for x in q if x['key'] != b['key']]); return self.send(200, {'ok': 1})
            if path == '/api/learn':
                items = [dict(r) for r in DB.execute('select * from items')]; MODEL = autotag.train(items, autotag.load_vision()); return self.send(200, {'trained_on': MODEL.n})
            if path == '/api/tidy/scan':
                return self.send(200, ingest.job('tidy scan', 0, lambda st: tidy.scan(lambda n: st.__setitem__('done', n))))
            if path == '/api/tidy/verify': return self.send(200, {'verified': tidy.verify(set(b['ns']))})
            if path == '/api/tidy/apply': return self.send(200, tidy.apply(set(b['ns']), bool(b.get('force'))))
            if path == '/api/tidy/undo': return self.send(200, tidy.undo(b['batch']))
            if path == '/api/tidy/evict': ingest.evict(); return self.send(200, {'ok': 1})
            return self.send(404, {'error': 'not found'})
        except Exception as e: return self.send(500, {'error': str(e)})
    def file(self, f):
        if not f or not os.path.isfile(f): return self.send(404, {'error': 'missing'})
        self.send(200, open(f, 'rb').read(), mimetypes.guess_type(f)[0] or 'application/octet-stream')
    def media(self, f):   # Range streaming (opening a cloud-only video downloads it)
        size = os.path.getsize(f); rng = self.headers.get('Range'); start, end = 0, size - 1
        if rng:
            m = re.match(r'bytes=(\d*)-(\d*)', rng); start = int(m.group(1) or 0); end = int(m.group(2) or end)
        end = min(end, start + 8 * 1024 * 1024 - 1, size - 1)
        self.send_response(206 if rng else 200)
        self.send_header('Content-Type', mimetypes.guess_type(f)[0] or 'video/mp4'); self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Range', f'bytes {start}-{end}/{size}'); self.send_header('Content-Length', str(end - start + 1)); self.end_headers()
        with open(f, 'rb') as fh: fh.seek(start); self.wfile.write(fh.read(end - start + 1))

if __name__ == '__main__':
    print(f"{CFG['name']} on http://localhost:{PORT}  ({len(IDX.items)} items from {CFG['library']})", flush=True)
    import socket
    ThreadingHTTPServer.request_queue_size = 256; ThreadingHTTPServer.daemon_threads = True   # a grid loads ~120 thumbnails at once
    class H6(ThreadingHTTPServer): address_family = socket.AF_INET6
    threading.Thread(target=watcher, daemon=True).start()
    v4 = ThreadingHTTPServer(('127.0.0.1', PORT), H)   # local only, never on the network
    try: threading.Thread(target=H6(('::1', PORT), H).serve_forever, daemon=True).start()   # browsers may resolve localhost to ::1
    except OSError: pass
    v4.serve_forever()
