"""Adapter: sync an iPhone over USB, and merge what earlier runs recorded (ingest_state.jsonl, plus catalogue.csv and tag files if you
have them). Matches library files by file name. Returns {file name: fields}. Enable in config.json:
  "adapters": [{"type": "phone_pipeline"}]
Optional: workdir (records and listings, default data/phone), tools (default tools/phone), photos_archive, in_use, me_tag, approver."""
import json, os, csv, glob, re
import datetime as dt

def gps(s):
    m = re.match(r'([+-]\d+\.?\d*)([+-]\d+\.?\d*)', s or '')
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)

def load(opts):
    R = os.path.expanduser(opts['workdir']); who = opts.get('me_tag', 'me')   # the word your own tags use for you
    state = _jl(f'{R}/ingest_state.jsonl')
    cat = {r[0]: r for r in csv.reader(open(f'{R}/catalogue.csv'))} if os.path.exists(f'{R}/catalogue.csv') else {}
    detail = {}
    for f in sorted(glob.glob(f'{R}/detail/tags_*.jsonl')):
        for l in open(f):
            try: x = json.loads(l); detail.setdefault(x['id'], {}).update({k: v for k, v in x.items() if v not in (None, '')})
            except Exception: pass
    ptag = {}
    for d in ('photo_tag', 'story_tag'):
        if not os.path.exists(f'{R}/{d}/manifest.json'): continue
        man = json.load(open(f'{R}/{d}/manifest.json'))
        for f in glob.glob(f'{R}/{d}/out_*.jsonl'):
            for l in open(f):
                try: x = json.loads(l); ptag.setdefault(man[x['sheet']][int(x['n']) - 1], {}).update(x)
                except Exception: pass
    out = {}
    for s in state:
        c = cat.get(s['id'], []) + [''] * 31; dt_ = detail.get(s['id'], {}); pt = ptag.get(s.get('key', ''), {})
        lat, lon = gps(s.get('gps'))
        me = bool(who in (s.get('people') or '') or dt_.get(who) or pt.get(who) or who in c[6])
        out[s['name']] = {k: v for k, v in dict(
            id=s['id'], date=s['date'][:19], chapter=s.get('chapter', ''), shot=s.get('shot') or pt.get('what') or c[2],
            notes=' '.join(x for x in (dt_.get('notes', ''), pt.get('why', ''), c[25]) if x), light=s.get('light') or c[4],
            framing=c[15] or dt_.get('framing', ''), move=c[16] or dt_.get('move', ''), mood=c[24] or dt_.get('mood', ''),
            beat=c[23] or dt_.get('beat', ''), quality=(dt_.get('quality') or pt.get('quality') or c[25].split(';')[0]).strip(),
            me=int(me), place=c[3] or dt_.get('place', '') or pt.get('place', ''), area=s.get('area', '') or c[27], lat=lat, lon=lon,
            orient=s.get('orient', ''), w=s.get('w') or 0, h=s.get('h') or 0, fps=s.get('fps') or 0, dur=float(s.get('dur') or 0),
            audio=int(bool(s.get('audio'))), tags=', '.join(x for x in [c[6]] + [i.replace('-', ' ') for i in s.get('ideas', [])] if x), used=c[7], drive=c[11], season=s.get('season', ''), tod=s.get('tod', '')
        ).items() if v not in (None, '')}
    return out


def max_id(prefix, opts):
    """Highest BR number already used by the pipeline (so the app never reuses an ID)."""
    R = os.path.expanduser(opts['workdir']); n = 0
    p = f'{R}/ingest_state.jsonl'
    if os.path.exists(p):
        for l in open(p):
            try:
                i = json.loads(l)['id']
                if i.startswith(prefix + '-'): n = max(n, int(i.split('-')[1]))
            except Exception: pass
    return n

def after_file(row, rec, opts):
    """Keep the pipeline's catalogue source (ingest_state.jsonl) in step, so the Sheet export and old tools still work."""
    R = os.path.expanduser(opts['workdir'])
    import datetime as dt
    open(f'{R}/ingest_state.jsonl', 'a').write(json.dumps(dict(
        id=row['id'], key=row['key'], name=row['name'], folder=f"{row['category']}/{row['sub']}", kind=row['kind'], shot=row['shot'], light=row['light'],
        date=row['date'], season=row['season'], tod=row['tod'], w=row['w'], h=row['h'], fps=row['fps'], audio=bool(row['audio']), gps='', dur=row['dur'],
        orient=row['orient'], size=row['size'], phone_size=row['size'], md5='', people='', year=row['year'], area='', chapter=row['chapter'],
        ideas=[i for i in (row['tags'] or '').replace(' ', '-').split(',') if i], auto=True)) + '\n')


def known_md5(opts):
    """md5 → library item id (card + inbox imports record md5s)."""
    R = os.path.expanduser(opts['workdir']); key2id = {}
    for s in _jl(f'{R}/ingest_state.jsonl'):
        if s.get('key') and s.get('id'): key2id[s['key']] = s['id']; (s.get('md5') and key2id.__setitem__('md5:' + s['md5'], s['id']))
    out = {k[4:]: v for k, v in key2id.items() if k.startswith('md5:')}
    for f in ('dji_state.jsonl', 'inbox_meta.jsonl'):
        p = f'{R}/{f}'
        if not os.path.exists(p): continue
        for l in open(p):
            try:
                x = json.loads(l); key = x.get('key') or os.path.basename(x.get('dst', ''))
                if x.get('md5') and key in key2id: out[x['md5']] = key2id[key]
            except Exception: pass
    return out


def _latest_listing(R):
    import re
    nows = sorted((f for f in os.listdir(R) if re.fullmatch(r'now\d+\.json', f)), key=lambda f: int(re.findall(r'\d+', f)[0]))
    return nows[-1] if nows else None


RECENT_DAYS = 61

def copy_of(opts):
    """(phone file name, size) → (library id, library file name) for everything filed from the phone."""
    R = os.path.expanduser(opts['workdir']); out = {}
    for x in _jl(f'{R}/ingest_state.jsonl'):
        for sz in {x.get('phone_size'), x.get('size')}:
            if sz and x.get('key'): out[(x['key'].split('__', 1)[-1], int(sz))] = (x['id'], x['name'])
    return out

def keep_ids(opts):
    """(name, size) of what the owner ticked "keep on my phone"."""
    p = os.path.expanduser(opts['workdir']) + '/keep_ids.json'
    return {(n, int(z)) for n, z in json.load(open(p))} if os.path.exists(p) else set()

def keep(opts, rows):
    p = os.path.expanduser(opts['workdir']) + '/keep_ids.json'; now = keep_ids(opts) | {(r['name'], int(r['size'])) for r in rows}
    json.dump(sorted(now), open(p + '.new', 'w')); os.replace(p + '.new', p); return len(now)

def in_use(opts):
    """Library ids and phone file names used in an open edit, from a JSON list another tool keeps (opts.in_use). None = asked for but unreadable."""
    if not opts.get('in_use'): return set()
    try: return set(json.load(open(os.path.expanduser(opts['in_use']))))
    except (OSError, ValueError, TypeError): return None

def phone_plan(opts, find=None, recent_days=RECENT_DAYS):
    """The videos that could come OFF the phone. Photos always stay. A video is offered only when it is older than recent_days,
    is filed in the library with the same size (find(library name) → path, checked on disk), isn't on a keep list, isn't in an
    open edit and isn't half of a Live/edited pair (USB can't remove those). Anything unclear stays on the phone."""
    R = os.path.expanduser(opts['workdir']); lst = _latest_listing(R)
    if not lst: return None
    L = json.load(open(f'{R}/{lst}')); filed = copy_of(opts); mine = keep_ids(opts); busy = in_use(opts)
    old_keep = set(json.load(open(f'{R}/keep_all.json'))) if os.path.exists(f'{R}/keep_all.json') else set()
    stuck = not_exportable(opts) | {x['key'] for x in airdrop_needed(opts)}
    groups = {}
    for r in L: groups.setdefault(_stem(r['key']), []).append(r['key'])
    now = dt.datetime.now(dt.timezone.utc); safe, pairs, held = [], [], collections_counter()
    for r in L:
        k = r['key']; me = (r['name'], r['size'])
        if r['uti'] != 'public.movie': held['photos (always stay)'] += 1; continue
        try: age = (now - dt.datetime.fromisoformat(r['date'].replace('Z', '+00:00'))).days
        except Exception: held['videos with no clear date'] += 1; continue
        if age < recent_days: held['videos from the last 2 months'] += 1; continue
        if k in old_keep or me in mine: held['videos you keep'] += 1; continue
        if k in stuck or me not in filed: held['videos with no checked copy'] += 1; continue
        if len(groups[_stem(k)]) > 1: held['halves of a pair'] += 1; pairs.append(k); continue
        i, name = filed[me]
        if busy is None or i in busy or r['name'] in busy: held['videos in an open edit' if busy is not None else 'waiting for the open edits list'] += 1; continue
        if find:
            p = find(name)
            if not p or not os.path.exists(p) or os.path.getsize(p) != r['size']: held['videos with no checked copy'] += 1; continue
        safe.append({'key': k, 'name': r['name'], 'size': r['size'], 'date': r['date'][:10], 'dur': round(r.get('duration') or 0), 'id': i, 'file': name})
    safe.sort(key=lambda x: -x['size'])
    return {'listing': lst, 'phone_items': len(L), 'phone_bytes': sum(r['size'] for r in L), 'safe': safe, 'pairs': pairs, 'held': dict(held),
            'safe_bytes': sum(x['size'] for x in safe), 'recent_days': recent_days}


def collections_counter():
    import collections
    return collections.Counter()


def ledger_seed(opts):
    """Source files already imported by earlier runs (card paths), so the app never copies them twice."""
    R = os.path.expanduser(opts['workdir']); out = []
    p = f'{R}/dji_state.jsonl'
    if os.path.exists(p):
        for l in open(p):
            try: out.append(json.loads(l)['src'])
            except Exception: pass
    return out


def phone_dates(opts):
    """Why the phone's own order looks wrong: capture date vs. the order things landed on the phone (file number = order added)."""
    import re, datetime as dt
    R = os.path.expanduser(opts['workdir']); lst = _latest_listing(R)
    if not lst: return None
    L = json.load(open(f'{R}/{lst}')); seq = []
    for r in L:
        m = re.match(r'IMG_E?(\d{4})\.', r['name'])
        if m: seq.append((int(m[1]), r['date'], r['name']))
    seq.sort(); mx = ''; late = []
    for n, d, nm in seq:
        if mx and (dt.date.fromisoformat(mx[:10]) - dt.date.fromisoformat(d[:10])).days > 365: late.append((nm, d[:10]))
        mx = max(mx, d)
    edge = [r for r in L if r['folder'][:6] != r['date'][:4] + r['date'][5:7]]
    byyear = {}
    for nm, d in late: byyear[d[:4]] = byyear.get(d[:4], 0) + 1
    return {'listing': lst, 'items': len(L), 'added_later_than_captured': len(late), 'by_capture_year': dict(sorted(byyear.items())),
            'examples': [{'name': n, 'captured': d} for n, d in late[:12]], 'month_edge_zone': len(edge)}


# ======================= Phone sync: list → back up → (app ingests) → plan. Copies only: nothing is ever deleted. =======================
import time, shutil, subprocess

def _tools(opts):
    return os.path.expanduser(opts.get('tools') or os.path.join(os.path.dirname(os.path.dirname(os.path.expanduser(opts['workdir']).rstrip('/'))), 'tools', 'phone'))

def _archive(opts):
    if opts.get('photos_archive'): return os.path.expanduser(opts['photos_archive'])
    from core.config import load
    return os.path.join(os.path.dirname(load()['library'].rstrip('/')), 'Phone Photos')

def _inbox(opts):
    from core.config import load
    c = load(); return os.path.join(c['library'], c.get('ingest', {}).get('inbox', '00_INBOX'))

def _jl(p):
    out = []
    if os.path.exists(p):
        for l in open(p):
            try: out.append(json.loads(l))
            except Exception: pass
    return out

def _stem(k): return re.sub(r'__IMG_E', '__IMG_', re.sub(r'\.[^.]+$', '', k))

def backed_up_keys(opts):
    """Every phone key that already has a size-verified copy (any earlier run)."""
    R = os.path.expanduser(opts['workdir']); have = {}
    for f in ('ingest_state.jsonl', 'inbox_state.jsonl', 'photos_state.jsonl', 'live_state.jsonl'):
        for x in _jl(f'{R}/{f}'):
            if x.get('key'): have[x['key']] = int(x.get('phone_size') or x.get('size') or 0)
    return have

def backed_up_ids(opts):
    """(file name, size) of everything with a copy. The phone's folder letters in keys (202611_a/b/c) shift between listings, so the
    same key can be a different file later: identity is name + size, never the key alone."""
    R = os.path.expanduser(opts['workdir']); out = set()
    for f in ('ingest_state.jsonl', 'inbox_state.jsonl', 'photos_state.jsonl', 'live_state.jsonl'):
        for x in _jl(f'{R}/{f}'):
            if not x.get('key'): continue
            for sz in {x.get('phone_size'), x.get('size')}:
                if sz: out.add((x['key'].split('__', 1)[-1], int(sz)))
    return out

def airdrop_needed(opts):
    p = os.path.expanduser(opts['workdir']) + '/airdrop_needed.json'
    return json.load(open(p)) if os.path.exists(p) else []

class Stopped(Exception): pass

def _pgrep(opts):   # opts.srv_pattern (a pgrep -f pattern) lets tests use a fake server without touching a real one
    return ['pgrep', '-f', opts['srv_pattern']] if opts.get('srv_pattern') else ['pgrep', '-x', 'phone_srv']

def phone_connected(opts):
    return subprocess.run(_pgrep(opts), capture_output=True).returncode == 0

def _kill_srv(opts):
    subprocess.run(['pkill'] + _pgrep(opts)[1:], capture_output=True)

def not_exportable(opts):
    p = os.path.expanduser(opts['workdir']) + '/photos_not_exportable.json'
    return set(json.load(open(p))) if os.path.exists(p) else set()

def refused_items(opts):
    """Everything the phone will not hand over by cable: the app's own list plus the older not-exportable list (resolved from the latest listing)."""
    out = {x['key']: x for x in airdrop_needed(opts)}; R = os.path.expanduser(opts['workdir']); lst = _latest_listing(R)
    ne = not_exportable(opts)
    if lst and ne:
        for r in json.load(open(f'{R}/{lst}')):
            if r['key'] in ne and r['key'] not in out:
                out[r['key']] = {'key': r['key'], 'name': r['name'], 'date': r['date'][:10], 'kind': 'video' if r['uti'] == 'public.movie' else 'photo', 'size': r['size']}
    return list(out.values())

def list_phone(opts, log=lambda m: None, stop=lambda: False):
    """Fresh listing → work/phone/nowNN.json (NN = next number). Raises a plain-English error when the phone is locked or missing."""
    R = os.path.expanduser(opts['workdir']); T = _tools(opts)
    _kill_srv(opts); time.sleep(1)
    nums = [int(re.findall(r'\d+', f)[0]) for f in os.listdir(R) if re.fullmatch(r'now\d+\.json', f)]
    out = f'now{(max(nums) if nums else 0) + 1}.json'
    log('Listing the phone (keep it unlocked)…')
    try: p = subprocess.run([f'{T}/phone', 'list', out], cwd=R, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired: raise RuntimeError('Phone did not answer in 5 minutes. Unlock it and try again.')
    txt = (p.stdout or '') + (p.stderr or '')
    if p.returncode != 0 or not os.path.exists(f'{R}/{out}'):
        raise RuntimeError('Phone is locked or not connected: ' + (txt.strip().splitlines() or ['no answer'])[-1])
    L = json.load(open(f'{R}/{out}'))
    if not L: raise RuntimeError('Phone listing is empty: it is probably locked. Unlock it and try again.')
    log(f'{len(L):,} items on the phone'); return out

def classify_new(opts, L):
    """Split a listing into what still needs a copy. live = zero-length video half of a Live Photo (kept apart, never tagged)."""
    have = backed_up_ids(opts); skip = {x['key'] for x in airdrop_needed(opts)} | not_exportable(opts)
    photos_stem = {_stem(r['key']) for r in L if r['uti'] != 'public.movie'}
    new = {'photos': [], 'videos': [], 'live': [], 'waiting_airdrop': []}
    for r in L:
        k = r['key']
        if (r['name'], r['size']) in have: continue
        if k in skip: new['waiting_airdrop'].append(r); continue
        if r['uti'] != 'public.movie': new['photos'].append(r)
        elif (r.get('duration') or 0) == 0 and _stem(k) in photos_stem: new['live'].append(r)
        else: new['videos'].append(r)
    return new

def _evict(opts, d):   # makes cloud copies online-only (frees disk); never removes data
    e = f'{_tools(opts)}/evict'
    if os.path.exists(e): subprocess.run([e, d], capture_output=True)

def _start_srv(opts):
    R = os.path.expanduser(opts['workdir']); Q = f'{R}/queue'; os.makedirs(Q, exist_ok=True)
    if os.path.exists(f'{Q}/STOP'): os.rename(f'{Q}/STOP', f'{Q}/STOP.prev-{time.strftime("%H%M%S")}')
    for f in os.listdir(Q):
        if f.endswith('.job.running'): os.rename(f'{Q}/{f}', f'{Q}/{f}.cancelled')   # stale from an unplug: set aside, never deleted
    if not phone_connected(opts):
        subprocess.Popen([f'{_tools(opts)}/phone_srv', 'serve', Q], stdout=open(f'{R}/server.log', 'a'), stderr=subprocess.STDOUT, cwd=R, start_new_session=True)
        for _ in range(40):   # give it a moment to come up before anyone checks
            if phone_connected(opts): break
            time.sleep(0.25)

def stop_srv(opts):
    R = os.path.expanduser(opts['workdir']); open(f'{R}/queue/STOP', 'w').close(); time.sleep(opts.get('stop_wait', 22)); _kill_srv(opts)

def _get(opts, keys, dl, log, tag, wait_s=3600, stop=lambda: False):
    """One queue job in 'get' mode; returns when phone_srv marks it done. Restarts the server once after an unplug."""
    R = os.path.expanduser(opts['workdir']); Q = f'{R}/queue'; os.makedirs(dl, exist_ok=True)
    json.dump({'mode': 'get', 'dir': dl, 'keys': keys}, open(f'{Q}/{tag}.job', 'w')); t0 = time.time(); restarts = 0
    while not os.path.exists(f'{Q}/{tag}.job.done'):
        time.sleep(opts.get('poll', 3))
        if stop(): raise Stopped('Stopped. Copies so far are kept; press Sync to continue.')
        if not phone_connected(opts):
            if restarts >= 1: raise RuntimeError('Phone disconnected or locked. Plug in, unlock and press Sync again; it resumes where it stopped.')
            restarts += 1; log('Phone server stopped, restarting once…'); _start_srv(opts)
            if not os.path.exists(f'{Q}/{tag}.job.done'): json.dump({'mode': 'get', 'dir': dl, 'keys': keys}, open(f'{Q}/{tag}.job', 'w'))   # the half-done one was set aside
        if time.time() - t0 > wait_s: raise RuntimeError('A batch took over an hour; stopped. Press Sync again to resume.')

def backup(opts, new, log=lambda m: None, tick=lambda n: None, min_free_gb=5, stop=lambda: False):
    """Copy every new item (photos → <archive>/YYYY/YYYY-MM, videos → library inbox, live halves → <archive>/_live-halves/YYYY).
    Size-verified against the phone's own size; evicts after each batch; refused items go to airdrop_needed.json. Never deletes."""
    R = os.path.expanduser(opts['workdir']); A = _archive(opts); INB = _inbox(opts); T = _tools(opts)
    DL = f'{R}/sync_dl'; stamp = time.strftime('s%m%d%H%M'); n = 0; refused = []; res = {'photos': 0, 'videos': 0, 'live': 0, 'bytes': 0}
    _start_srv(opts)
    for kind, items, size in (('photos', new['photos'], 20), ('videos', new['videos'], 5), ('live', new['live'], 20)):
        by = {r['key']: r for r in items}; keys = list(by)
        for i in range(0, len(keys), size):
            if stop(): raise Stopped('Stopped. Copies so far are kept; press Sync to continue.')
            for _try in range(4):
                if shutil.disk_usage('/').free / 1e9 >= min_free_gb: break
                for d in (A, INB): _evict(opts, d)
                time.sleep(opts.get('poll', 3) * 5)
            else: raise RuntimeError(f'Less than {min_free_gb} GB free on this Mac even after making copies online-only. Free some space, then press Sync: it resumes where it stopped.')
            b = keys[i:i + size]; _get(opts, b, DL, log, f'{stamp}_{kind[0]}{i // size:03d}', stop=stop)
            for k in b:
                p = f'{DL}/{k}'; r = by[k]
                if not os.path.exists(p) or os.path.getsize(p) != r['size']:
                    if os.path.exists(p): os.rename(p, p + '.partial')   # set aside, never deleted
                    if len(b) > 1: _get(opts, [k], DL, log, f'{stamp}_{kind[0]}{i // size:03d}r{b.index(k)}', stop=stop)   # one retry on its own
                    if not os.path.exists(p) or os.path.getsize(p) != r['size']: refused.append(r); continue
                y = r['date'][:4] if r['date'][:4].isdigit() else 'unknown-date'; ym = r['date'][:7] if y != 'unknown-date' else y
                if kind == 'videos': d, state, rel = INB, 'inbox_state.jsonl', f'00_INBOX/{k}'
                elif kind == 'live': d, state, rel = f'{A}/_live-halves/{y}', 'live_state.jsonl', f'_live-halves/{y}/{k}'
                else: d, state, rel = f'{A}/{y}/{ym}', 'photos_state.jsonl', f'{y}/{ym}/{k}'
                os.makedirs(d, exist_ok=True); shutil.move(p, f'{d}/{k}')
                if os.path.getsize(f'{d}/{k}') != r['size']: raise RuntimeError(f'size changed while copying {k}')
                open(f'{R}/{state}', 'a').write(json.dumps({'key': k, 'size': r['size'], 'date': r['date'], 'path': rel}) + '\n')
                res[kind] += 1; res['bytes'] += r['size']; n += 1; tick(n)
                if kind == 'photos': open(f'{R}/to_tag.txt', 'a').write(f'{d}/{k}\n')   # on disk, so a stop or a failure can't lose it
            for d in (A, INB): _evict(opts, d)
            log(f"{kind}: {res[kind]} copied")
    if refused:
        old = {x['key']: x for x in airdrop_needed(opts)}
        for r in refused: old[r['key']] = {'key': r['key'], 'name': r['name'], 'date': r['date'][:10], 'kind': 'video' if r['uti'] == 'public.movie' else 'photo', 'size': r['size']}
        json.dump(list(old.values()), open(f'{R}/airdrop_needed.json', 'w'), indent=1); write_airdrop_page(opts)
    res['refused'] = [r['key'] for r in refused]; return res

def uploaded(path):
    """True when the copy is really in the cloud, not only waiting to go up. A plain folder counts as it is."""
    if '/CloudStorage/GoogleDrive' not in path: return os.path.exists(path)
    i = subprocess.run(['/usr/bin/xattr', '-p', 'com.google.drivefs.item-id#S', path], capture_output=True, text=True).stdout.strip()
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{20,}', i)) and not i.startswith('local')

def _delete(opts, rows, tag, words):
    """One delete job. The phone tool refuses a key whose size isn't the one ticked, because keys can move between listings."""
    R = os.path.expanduser(opts['workdir']); Q = f'{R}/queue'; d = f'{R}/deleted'; os.makedirs(d, exist_ok=True); _start_srv(opts)
    p = f'{Q}/{tag}.job'
    json.dump({'mode': 'delete', 'dir': d, 'keys': [r['key'] for r in rows], 'expect': {r['key']: r['size'] for r in rows}, 'approved': opts.get('approver', 'owner') + ': ' + words}, open(p + '.new', 'w')); os.rename(p + '.new', p)
    t0 = time.time()
    while not os.path.exists(p + '.done'):
        time.sleep(opts.get('poll', 3))
        if not phone_connected(opts): raise RuntimeError('The phone was unplugged or locked. Some may already be gone; press Sync to see what is left.')
        if time.time() - t0 > 900: raise RuntimeError('The phone took over 15 minutes to answer. Press Sync to see what is left.')

def remove(opts, ticked, find, words, log=lambda m: None):
    """Take the ticked videos off the phone. Everything is checked again on a fresh listing: the rules, the copy's size and that it
    is uploaded. Five go first and a new listing must prove they are gone before the rest go. Permanent on the phone."""
    R = os.path.expanduser(opts['workdir']); want = {(r['name'], int(r['size'])) for r in ticked}; stamp = time.strftime('d%m%d%H%M%S')
    def fresh():
        list_phone(opts, log); return phone_plan(opts, find)
    def there():
        return {(r['name'], r['size']) for r in json.load(open(f"{R}/{_latest_listing(R)}"))}
    log('Checking every copy again…'); go = [r for r in fresh()['safe'] if (r['name'], r['size']) in want and uploaded(find(r['file']))]
    left = len(want) - len(go); gone = []
    if not go: return {'removed': 0, 'bytes': 0, 'left': left, 'why': 'None of them passed the checks, so nothing was removed.'}
    why = ''; first, rest = go[:5], {(r['name'], r['size']) for r in go[5:]}
    def prove(rows):
        here = there(); ok = [r for r in rows if (r['name'], r['size']) not in here]; gone.extend(ok)
        with open(f'{R}/deleted/removed.jsonl', 'a') as f:
            for r in ok: f.write(json.dumps({'at': dt.datetime.now().isoformat(timespec='seconds'), 'by': words, **r}) + '\n')
        return len(ok) == len(rows)
    log(f'Removing the first {len(first)}…'); _delete(opts, first, stamp + '_first', words); plan = fresh()
    if not prove(first): why = 'The phone kept some of the first ones, so I stopped there.'
    elif rest:
        todo = [r for r in plan['safe'] if (r['name'], r['size']) in rest]
        for i in range(0, len(todo), 40): log(f'Removing {len(first) + i + 1} to {len(first) + min(i + 40, len(todo))} of {len(go)}…'); _delete(opts, todo[i:i + 40], f'{stamp}_{i:04d}', words)
        list_phone(opts, log)
        if not prove(todo): why = 'The phone kept some of them.'
    return {'removed': len(gone), 'bytes': sum(r['size'] for r in gone), 'left': len(want) - len(gone), 'why': why or (f'{left} no longer passed the checks and stayed.' if left else '')}

def write_airdrop_page(opts):
    R = os.path.expanduser(opts['workdir']); items = sorted(refused_items(opts), key=lambda x: (x['kind'], x['date']), reverse=True); os.makedirs(f'{R}/review', exist_ok=True)
    rows = ''.join(f"<tr><td>{x['name']}</td><td>{x['date']}</td><td>{x['kind']}</td></tr>" for x in items)
    open(f'{R}/review/airdrop_needed.html', 'w').write(f"<!doctype html><meta charset=utf-8><title>AirDrop these</title><body style='font:15px system-ui;margin:30px'><h2>The phone would not hand these over by cable ({len(items)})</h2>"
        f"<p>In Photos on the phone, select them, tap Share, AirDrop to this Mac, and save into <b>~/Downloads/AirDrop-phone</b>. Vault picks them up from there. The phone keeps its copies.</p><table cellpadding=6><tr><th align=left>Name</th><th align=left>Date</th><th align=left>Kind</th></tr>{rows}</table>")


def to_tag(opts, done=lambda p: False, save=False):
    """Copied photos still waiting to be tagged. done(path) → already filed, queued or unusable."""
    p = os.path.expanduser(opts['workdir']) + '/to_tag.txt'
    if not os.path.exists(p): return []
    left = photo_paths_to_ingest([x for x in dict.fromkeys(open(p).read().splitlines()) if os.path.exists(x) and not done(x)])
    if save: open(p + '.new', 'w').write(''.join(x + '\n' for x in left)); os.replace(p + '.new', p)
    return left

def photo_paths_to_ingest(paths):
    """Backed-up photos worth tagging: skip screenshots (PNG) and the original of an edited pair (the edit is the main file)."""
    names = {os.path.basename(p) for p in paths}
    return [p for p in paths if not p.lower().endswith('.png') and not (re.sub(r'__IMG_', '__IMG_E', os.path.basename(p)) in names)]

def phone_items(opts, sort='taken', late_only=False, limit=300, offset=0):
    """The latest phone listing as a list. sort: taken (date taken, default) | added (order it landed on the phone = file number).
    late_only: only items added to the phone long after they were taken (old photos saved/AirDropped later)."""
    R = os.path.expanduser(opts['workdir']); lst = _latest_listing(R)
    if not lst: return {'error': 'no phone listing yet'}
    L = json.load(open(f'{R}/{lst}')); have = backed_up_ids(opts); seq = []
    for r in L:
        m = re.match(r'IMG_E?(\d{4})\.', r['name']); seq.append((int(m[1]) if m else 0, r))
    mx = ''; late = set()
    for n, r in sorted(seq, key=lambda t: t[0]):
        if n and mx and (dt.date.fromisoformat(mx[:10]) - dt.date.fromisoformat(r['date'][:10])).days > 365: late.add(r['key'])
        if n: mx = max(mx, r['date'])
    num = {r['key']: n for n, r in seq}
    rows = [dict(key=r['key'], name=r['name'], date=r['date'][:10], size=r['size'], kind='video' if r['uti'] == 'public.movie' else 'photo',
                 backed_up=(r['name'], r['size']) in have, added_later=r['key'] in late) for _, r in seq if not late_only or r['key'] in late]
    rows.sort(key=(lambda x: num[x['key']]) if sort == 'added' else (lambda x: x['date']), reverse=True)
    return {'listing': lst, 'total': len(rows), 'items': rows[offset:offset + limit]}
