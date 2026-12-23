"""Ingest: bring new footage in with no AI calls.
  sources   : camera / SD cards (any volume with DCIM), a watch folder, or the library inbox (00_INBOX); optional adapters (iPhone).
  copy      : verified (size + md5), never touches the source, resumable (ledger), pauses when the Mac is low on space.
  process   : 3 frames + probe → Apple Vision (on-device) → learned tagger → auto-file when confident, else the review queue.
  Nothing is ever deleted: unusable clips are moved to <inbox>/_unusable, sources are only read."""
import os, sys, re, json, shutil, hashlib, subprocess, threading, time, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.config import load
from core.scan import PHOTO, VIDEO

CFG = load(); D = CFG['data']; TOOLS = os.path.join(CFG['root'], 'tools')
ING = CFG.get('ingest', {}); LIB = CFG['library']; INBOX = os.path.join(LIB, ING.get('inbox', '00_INBOX'))
FR = os.path.join(D, 'frames'); QT = os.path.join(D, 'qthumbs'); LEDGER = os.path.join(D, 'ledger.jsonl'); QUEUE = os.path.join(D, 'queue.json')
for d in (FR, QT): os.makedirs(d, exist_ok=True)
SKIP_EXT = {'.lrf', '.lrv', '.thm', '.xml', '.bim', '.mpl', '.cpi', '.ds_store'}
JOBS = {}; JLOCK = threading.Lock()

def free_gb(): return shutil.disk_usage('/').free / 1e9
def tag_of(p): return hashlib.sha1(p.encode()).hexdigest()[:12]

def evict():
    """Make uploaded cloud files online-only again (config ingest.evict_cmd, e.g. ["tools/phone/evict", "{inbox}"])."""
    cmd = ING.get('evict_cmd')
    if cmd: subprocess.run([c.replace('{inbox}', INBOX).replace('{library}', LIB) for c in cmd], capture_output=True)

def wait_for_space():
    while free_gb() < ING.get('min_free_gb', 6): evict(); time.sleep(20)

def ledger():
    L = {}
    import importlib
    for a in CFG.get('adapters', []):
        m = importlib.import_module(f"adapters.{a['type']}")
        if hasattr(m, 'ledger_seed'):
            for src in m.ledger_seed(a): L[src] = {'src': src, 'state': 'filed', 'how': 'earlier run'}
    if os.path.exists(LEDGER):
        for l in open(LEDGER):
            try: x = json.loads(l); L[x['src']] = x
            except Exception: pass
    return L

def ledger_add(**kw): open(LEDGER, 'a').write(json.dumps(dict(kw, when=dt.datetime.now().isoformat(timespec='seconds'))) + '\n')

# ---------- sources ----------
def media_files(root):
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith('.') and x not in ('_unusable', '_not-broll')]
        for f in sorted(files):
            e = os.path.splitext(f)[1].lower()
            if f.startswith('.') or e in SKIP_EXT or (e not in PHOTO and e not in VIDEO): continue
            yield os.path.join(d, f)

def sources():
    out = []; led = ledger()
    for v in sorted(os.listdir('/Volumes')):
        p = f'/Volumes/{v}'
        if os.path.isdir(f'{p}/DCIM') and os.path.ismount(p):
            fs = [f for f in media_files(f'{p}/DCIM') if f not in led]; out.append({'type': 'card', 'name': v, 'path': p, 'new': len(fs), 'bytes': sum(os.path.getsize(f) for f in fs), 'total': sum(1 for _ in media_files(f'{p}/DCIM'))})
    for w in ING.get('watch', []):
        w = os.path.expanduser(w)
        if os.path.isdir(w):
            fs = [f for f in media_files(w) if f not in led]; out.append({'type': 'folder', 'name': os.path.basename(w), 'path': w, 'new': len(fs), 'bytes': sum(os.path.getsize(f) for f in fs), 'total': len(fs)})
    if os.path.isdir(INBOX):
        fs = [f for f in media_files(INBOX) if f not in led or led[f].get('state') != 'filed']
        out.append({'type': 'inbox', 'name': 'Library inbox', 'path': INBOX, 'new': len(fs), 'bytes': sum(os.path.getsize(f) for f in fs), 'total': len(fs)})
    return out

# ---------- probe + frames ----------
def _size(path, *keys):
    out = subprocess.run(['sips'] + [a for k in keys for a in ('-g', k)] + [path], capture_output=True, text=True, timeout=300).stdout
    return [int(m[1]) if (m := re.search(rf'{k}: (\d+)', out)) else 0 for k in keys]

def still(path):
    """HEIC → a JPEG beside the frames. iPhone photos are stored as tiles, and ffmpeg 9 won't scale a tiled image."""
    if os.path.splitext(path)[1].lower() not in ('.heic', '.heif'): return path
    o = f'{FR}/{tag_of(path)}_src.jpg'
    if not os.path.exists(o):
        w, h = _size(path, 'pixelWidth', 'pixelHeight')
        subprocess.run(['sips', '-s', 'format', 'jpeg', '-Z', str(min(2400, max(w, h) or 2400)), path, '--out', o], capture_output=True, timeout=300)
    return o

def probe(path):
    pr = json.loads(subprocess.run(['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_streams', '-show_format', path], capture_output=True, text=True).stdout or '{}')
    v = next((s for s in pr.get('streams', []) if s.get('codec_type') == 'video'), {}); tags = pr.get('format', {}).get('tags', {}) or {}
    rot = 0
    for sd in v.get('side_data_list', []) or []:
        if 'rotation' in sd: rot = abs(int(sd['rotation']))
    w, h = int(v.get('width', 0) or 0), int(v.get('height', 0) or 0)
    if rot in (90, 270): w, h = h, w
    if os.path.splitext(path)[1].lower() in ('.heic', '.heif'): w, h = _size(path, 'pixelWidth', 'pixelHeight')   # ffprobe only sees one tile
    num, den = (v.get('avg_frame_rate', '0/1') + '/1').split('/')[:2]
    fps = round(float(num) / float(den), 2) if float(den or 0) else 0
    created = tags.get('com.apple.quicktime.creationdate') or tags.get('creation_time') or ''
    return {'w': w, 'h': h, 'fps': fps, 'dur': round(float(pr.get('format', {}).get('duration', 0) or 0), 1),
            'audio': any(s.get('codec_type') == 'audio' for s in pr.get('streams', [])), 'gps': tags.get('com.apple.quicktime.location.ISO6709', ''), 'created': created}

def when_of(path, pb):
    n = os.path.basename(path)
    m = re.search(r'(20\d{2})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})', n)
    try:
        if m: return dt.datetime(*[int(x) for x in m.groups()])
    except ValueError: pass
    c = pb.get('created', '')
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%S.%f%z', '%Y-%m-%dT%H:%M:%S'):
        try: return dt.datetime.strptime(c.replace('Z', '+0000'), fmt).replace(tzinfo=None)
        except ValueError: pass
    return dt.datetime.fromtimestamp(os.path.getmtime(path))

def make_frames(path, key, pb):
    ext = os.path.splitext(path)[1].lower(); out = []
    pts = (0.1, 0.5, 0.9) if ext in VIDEO else (0,)
    for i, f in enumerate(pts, 1):
        o = f'{FR}/{key}_{i}.jpg'
        if not os.path.exists(o):
            cmd = ['ffmpeg', '-loglevel', 'error', '-y'] + (['-ss', str(pb['dur'] * f)] if ext in VIDEO else []) + ['-i', still(path), '-frames:v', '1', '-vf', 'scale=-2:480', o]
            subprocess.run(cmd, capture_output=True, timeout=300)
        if os.path.exists(o): out.append(o)
    if out and ext in ('.heic', '.heif'):   # the frame is the right way up, the stored size may not be
        fw, fh = _size(out[0], 'pixelWidth', 'pixelHeight')
        if (fh > fw) != (pb['h'] > pb['w']): pb['w'], pb['h'] = pb['h'], pb['w']
    return out

def ocr_text(path, pb, key, n=3):
    """Text-in-image from n larger frames (the 480px frames lose small print on boxes/labels). Only used when config "rules" exist."""
    ext = os.path.splitext(path)[1].lower(); pts = (0.1, 0.35, 0.6, 0.85)[:n] if ext in VIDEO else (0,); fs = []
    for i, f in enumerate(pts):
        o = f'{FR}/{key}_ocr{i}.jpg'
        if not os.path.exists(o):
            cmd = ['ffmpeg', '-loglevel', 'error', '-y'] + (['-ss', str(pb['dur'] * f)] if ext in VIDEO else []) + ['-i', still(path), '-frames:v', '1', '-vf', 'scale=-2:1280', o]
            try: subprocess.run(cmd, capture_output=True, timeout=300)
            except Exception: pass
        if os.path.exists(o): fs.append(o)
    seen, out = set(), []
    for x in vision_batch(fs).values():
        for w in (x.get('text') or '').split():
            if w.lower() not in seen: seen.add(w.lower()); out.append(w)
    return ' '.join(out)

def rules_for(labels, ocr, name):
    """Rule hits for one item (config "rules"), matched on Vision labels + OCR text + file name."""
    from core import autotag
    return autotag.match_rules(autotag.rule_hay(labels, ocr, name))

# ---------- verified copy ----------
def copy_verified(src, dst):
    h = hashlib.md5(); tmp = dst + '.part'
    with open(src, 'rb') as a, open(tmp, 'wb') as b:
        for c in iter(lambda: a.read(1 << 22), b''): h.update(c); b.write(c)
    if os.path.getsize(tmp) != os.path.getsize(src): os.remove(tmp); raise IOError('size mismatch')
    if ING.get('verify_md5', True):
        h2 = hashlib.md5()
        with open(tmp, 'rb') as f:
            for c in iter(lambda: f.read(1 << 22), b''): h2.update(c)
        if h2.hexdigest() != h.hexdigest(): os.remove(tmp); raise IOError('md5 mismatch')
    os.rename(tmp, dst); return h.hexdigest()

def wait(st, every=2):
    while st['running']: time.sleep(every)
    return st

def job(name, total, fn):
    st = {'name': name, 'total': total, 'done': 0, 'current': '', 'errors': [], 'log': [], 'running': True, 'started': dt.datetime.now().isoformat(timespec='seconds')}
    with JLOCK: JOBS[name] = st
    def run():
        try: fn(st)
        except Exception as e: st['errors'].append(str(e))
        st['running'] = False
    threading.Thread(target=run, daemon=True).start(); return st

def import_source(src_path, on_done=None):
    """Copy every new media file from a card/folder into the library inbox (verified), extract frames, then process."""
    led = ledger(); files = [f for f in media_files(src_path) if f not in led]; os.makedirs(INBOX, exist_ok=True)
    def work(st):
        for f in files:
            st['current'] = os.path.basename(f)
            try:
                wait_for_space(); e = os.path.splitext(f)[1].lower()
                d = when_of(f, probe(f) if e in VIDEO else {'created': ''})
                name = f"{d:%Y%m%d}_{os.path.basename(f)}" if not re.match(r'.*20\d{6}', os.path.basename(f)) else os.path.basename(f)
                dst = os.path.join(INBOX, name); md5 = copy_verified(f, dst)
                ledger_add(src=f, size=os.path.getsize(dst), md5=md5, inbox=name, state='copied')
            except Exception as ex: st['errors'].append(f'{os.path.basename(f)}: {ex}')
            st['done'] += 1
        evict()
        if on_done: on_done()
    return job(f'import {os.path.basename(src_path)}', len(files), work)

# ---------- process: frames → vision → tag → file / queue ----------
def vision_batch(paths):
    if not os.path.exists(f'{TOOLS}/vision') or not paths: return {}
    out = subprocess.run([f'{TOOLS}/vision'], input='\n'.join(paths) + '\n', capture_output=True, text=True, timeout=3600).stdout
    res = {}
    for l in out.splitlines():
        try: x = json.loads(l); res[x['path']] = x
        except Exception: pass
    return res

def load_queue():
    return json.load(open(QUEUE)) if os.path.exists(QUEUE) else []
def save_queue(q): json.dump(q, open(QUEUE, 'w'), indent=1)

def process_inbox(filer, model, vision_known, on_done=None, extra=None):
    """filer(rec, decision) files one item and returns its row. model = autotag.Model. Returns job state."""
    from core import autotag
    led = ledger(); q = load_queue(); queued = {x['inbox'] for x in q}
    todo = [f for f in list(media_files(INBOX)) + [x for x in (extra or []) if os.path.exists(x)] if os.path.basename(f) not in queued and (f not in led or led[f].get('state') != 'filed')]   # extra: files already in the library's archive (e.g. backed-up phone photos)
    keep = {os.path.abspath(x) for x in (extra or [])}   # backup copies: tagged and COPIED into the library, never moved out of the backup
    def work(st):
        ts = []
        for f in todo:
            st['current'] = os.path.basename(f)
            try:
                wait_for_space(); e = os.path.splitext(f)[1].lower(); pb = probe(f); key = tag_of(f); fr = make_frames(f, key, pb)
                if not fr: raise IOError('no frames');
                mid = fr[len(fr) // 2]; ts.append((f, pb, key, fr, mid))
            except Exception as ex: st['errors'].append(f'{os.path.basename(f)}: {ex}')
            st['done'] += 1; st['log'] = [f'framed {len(ts)}/{len(todo)}']
        evict()
        vis = vision_batch([t[4] for t in ts]); st['log'] = [f'vision done {len(vis)}']
        rows = [{'id': t[2], 'kind': 'Videos' if os.path.splitext(t[0])[1].lower() in VIDEO else 'Photos', 'date': when_of(t[0], t[1]).isoformat(timespec='seconds'),
                 'orient': 'vertical' if t[1]['h'] >= t[1]['w'] else 'horizontal'} for t in ts]
        vmap = {t[2]: vis.get(t[4], {}) for t in ts}
        if CFG.get('rules'):   # text rules need to read small print: look at larger frames too
            for t in ts:
                try:
                    extra_txt = ocr_text(t[0], t[1], t[2])
                    if extra_txt: vmap[t[2]]['text'] = (vmap[t[2]].get('text', '') + ' ' + extra_txt).strip()
                except Exception as ex: st['errors'].append(f'text {os.path.basename(t[0])}: {ex}')
        for t in ts:   # the big in-between copies are done with
            if os.path.exists(f'{FR}/{t[2]}_src.jpg'): os.remove(f'{FR}/{t[2]}_src.jpg')
        for v, t in zip(vmap.values(), ts): v['print'] = v.get('print', [])
        usable = [(r, t) for r, t in zip(rows, ts) if len(vmap[t[2]].get('print') or []) == 768]
        preds = {p['id']: p for p in model.predict([u[0] for u in usable], vmap)} if (model and usable) else {}
        for r, t in zip(rows, ts):
            f, pb, key, fr, mid = t; v = vmap[key]
            sharp, bright = autotag.metrics(mid); qual = autotag.quality(sharp, bright); p = preds.get(key)
            lab = ', '.join(l[0] for l in (v.get('labels') or [])[:8]); hits = rules_for(lab, v.get('text') or '', os.path.basename(f)); p = autotag.with_rules(p, hits)
            rec = {'path': f, 'inbox': os.path.basename(f), 'key': key, 'probe': pb, 'frames': fr, 'vision': v, 'kind': r['kind'], 'date': r['date'], 'orient': r['orient'],
                   'quality': qual, 'light': autotag.light(bright), 'ideas': sorted(set(autotag.ideas_for(v)) | {h['idea'] for h in hits if h['idea']}), 'faces': v.get('faces', 0), 'bright': bright, 'sharp': sharp,
                   'labels': ', '.join(l[0] for l in (v.get('labels') or [])[:8]), 'ocr': (v.get('text') or '')[:2000]}
            shutil.copy(mid, f'{QT}/{key}.jpg')
            rec['keep_source'] = os.path.abspath(f) in keep
            if qual == 'poor' and rec['keep_source']: ledger_add(src=f, state='unusable'); continue   # left where it is
            if qual == 'poor':   # black frame / lens covered: set aside (moved, never deleted)
                os.makedirs(f'{INBOX}/_unusable', exist_ok=True); shutil.move(f, f'{INBOX}/_unusable/{os.path.basename(f)}'); ledger_add(src=f, state='unusable'); st['log'].append(f'unusable {os.path.basename(f)}'); continue
            p = autotag.ask_if_edited(p, rec)
            if p and p['auto']:
                try: row = filer(rec, p); ledger_add(src=f, state='filed', id=row['id'], how=p.get('how', 'auto')); continue
                except Exception as ex: st['errors'].append(f'file {os.path.basename(f)}: {ex}')
            q.append({'inbox': rec['inbox'], 'key': key, 'path': f, 'kind': rec['kind'], 'date': rec['date'], 'quality': qual, 'faces': rec['faces'], 'labels': rec['labels'],
                      'keep_source': rec['keep_source'], 'suggest': p['top3'] if p else [], 'category': p['category'] if p else '', 'chapter': p['chapter'] if p else '', 'conf': round(p['category_conf'], 2) if p else 0,
                      'ideas': rec['ideas'], 'probs': p.get('probs', {}) if p else {}, 'rule': p.get('rule', '') if p else ''})
            json.dump({k: v2 for k, v2 in rec.items() if k != 'vision'} | {'vision': v}, open(f'{D}/qrec_{key}.json', 'w'))
        save_queue(q)
        if on_done: on_done()
    return job('process inbox', len(todo), work)


def rescore(filer, model, vision_known=None):
    """Re-score everything waiting in the queue with the current model + rules (+ larger-frame text reading when rules exist).
    Items a rule files confidently are filed (logged as 'rule'); everything else stays queued with fresh suggestions. Nothing is deleted."""
    from core import autotag
    q = load_queue(); keep = []; filed = []; errors = []
    for it in q:
        try:
            rp = f"{D}/qrec_{it['key']}.json"; rec = json.load(open(rp)); v = rec.get('vision') or {}; rec['path'] = it['path']
            if CFG.get('rules') and not rec.get('ocr_hires') and os.path.exists(it['path']):
                t = ocr_text(it['path'], rec['probe'], it['key'])
                if t: v['text'] = (v.get('text', '') + ' ' + t).strip(); rec['ocr'] = v['text'][:2000]
                rec['ocr_hires'] = True; rec['vision'] = v; json.dump(rec, open(rp, 'w'))
            p = None
            if model and len(v.get('print') or []) == 768:
                p = model.predict([{'id': it['key'], 'kind': rec['kind'], 'date': rec['date'], 'orient': rec['orient']}], {it['key']: v})[0]
            lab = ', '.join(l[0] for l in (v.get('labels') or [])[:8]); hits = rules_for(lab, v.get('text') or '', it['inbox']); p = autotag.with_rules(p, hits)
            if hits: rec['ideas'] = sorted(set(rec.get('ideas', [])) | {h['idea'] for h in hits if h['idea']})
            p = autotag.ask_if_edited(p, rec)
            if p and p['auto']:
                row = filer(rec, p); ledger_add(src=it['path'], state='filed', id=row['id'], how=p.get('how', 'auto')); filed.append({'key': it['key'], 'id': row['id'], 'folder': p['folder'], 'rule': p.get('rule', '')}); continue
            if p: it.update(suggest=p['top3'], category=p['category'], chapter=p['chapter'], conf=round(p['category_conf'], 2), probs=p.get('probs', {}), rule=p.get('rule', ''))
            if hits: it['ideas'] = rec['ideas']
        except Exception as ex: errors.append(f"{it.get('inbox')}: {ex}")
        keep.append(it)
    save_queue(keep); return {'queued': len(keep), 'filed': filed, 'errors': errors}
