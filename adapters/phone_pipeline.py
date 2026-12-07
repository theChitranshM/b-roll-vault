"""Adapter: richer metadata from the phone clean-up / B-roll pipeline (ingest_state.jsonl + catalogue.csv + agent tags).
Matches library files by file name. Returns {file name: fields}. Enable in config.json:
  "adapters": [{"type": "phone_pipeline", "workdir": "~/path/to/work/phone"}]"""
import json, os, csv, glob, re

def gps(s):
    m = re.match(r'([+-]\d+\.?\d*)([+-]\d+\.?\d*)', s or '')
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)

def load(opts):
    R = os.path.expanduser(opts['workdir'])
    state = [json.loads(l) for l in open(f'{R}/ingest_state.jsonl')]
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
        him = bool('him' in (s.get('people') or '') or dt_.get('him') or pt.get('him') or 'him' in c[6])
        out[s['name']] = {k: v for k, v in dict(
            id=s['id'], date=s['date'][:19], chapter=s.get('chapter', ''), shot=s.get('shot') or pt.get('what') or c[2],
            notes=' '.join(x for x in (dt_.get('notes', ''), pt.get('why', ''), c[25]) if x), light=s.get('light') or c[4],
            framing=c[15] or dt_.get('framing', ''), move=c[16] or dt_.get('move', ''), mood=c[24] or dt_.get('mood', ''),
            beat=c[23] or dt_.get('beat', ''), quality=(dt_.get('quality') or pt.get('quality') or c[25].split(';')[0]).strip(),
            him=int(him), place=c[3] or dt_.get('place', '') or pt.get('place', ''), area=s.get('area', '') or c[27], lat=lat, lon=lon,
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
    """md5 → library item id (DJI + inbox imports record md5s)."""
    R = os.path.expanduser(opts['workdir']); key2id = {}
    for l in open(f'{R}/ingest_state.jsonl'):
        try: s = json.loads(l); key2id[s['key']] = s['id']; (s.get('md5') and key2id.__setitem__('md5:' + s['md5'], s['id']))
        except Exception: pass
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


def phone_plan(opts, recent_days=61):
    """What could safely come OFF the phone: has a size-verified copy in Drive, not on the keep list, not recent raw edit footage,
    not half of a pair. Pairs (Live Photo / edited) are listed separately: USB cannot delete them reliably."""
    import re, datetime as dt
    R = os.path.expanduser(opts['workdir']); lst = _latest_listing(R)
    if not lst: return None
    L = json.load(open(f'{R}/{lst}')); have = {}
    for f, key in (('ingest_state.jsonl', 'key'), ('inbox_state.jsonl', 'key'), ('photos_state.jsonl', 'key')):
        for l in open(f'{R}/{f}'):
            try: x = json.loads(l); have[x[key]] = int(x.get('phone_size') or x.get('size') or 0)
            except Exception: pass
    keep = set(json.load(open(f'{R}/keep_all.json'))) if os.path.exists(f'{R}/keep_all.json') else set()
    stuck = set(json.load(open(f'{R}/photos_not_exportable.json'))) if os.path.exists(f'{R}/photos_not_exportable.json') else set()
    stem = lambda k: re.sub(r'__IMG_E', '__IMG_', re.sub(r'\.[^.]+$', '', k))
    groups = {}
    for r in L: groups.setdefault(stem(r['key']), []).append(r['key'])
    now = dt.datetime.now(dt.timezone.utc); safe, pairs, held = [], [], collections_counter()
    for r in L:
        k = r['key']
        if k not in have or have[k] != r['size']: held['no verified copy in Drive'] += 1; continue
        if k in keep: held['on your keep list'] += 1; continue
        if k in stuck: held['phone refuses export'] += 1; continue
        try: age = (now - dt.datetime.fromisoformat(r['date'].replace('Z', '+00:00'))).days
        except Exception: age = 9999
        if r['uti'] == 'public.movie' and re.search(r'__IMG_\d{4}\.(MOV|MP4)$', k, re.I) and age < recent_days: held['recent raw video (edit footage)'] += 1; continue
        (pairs if len(groups[stem(k)]) > 1 else safe).append({'key': k, 'size': r['size'], 'date': r['date'][:10], 'kind': 'video' if r['uti'] == 'public.movie' else 'photo'})
    return {'listing': lst, 'phone_items': len(L), 'safe': safe, 'pairs': pairs, 'held': dict(held), 'safe_bytes': sum(x['size'] for x in safe)}


def collections_counter():
    import collections
    return collections.Counter()


def ledger_seed(opts):
    """Source files already imported by earlier runs (DJI card paths), so the app never copies them twice."""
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
