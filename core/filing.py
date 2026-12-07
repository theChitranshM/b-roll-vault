"""Filing: give a new item its ID, move it from the inbox into <library>/<Videos|Photos>/<category>/<sub>/<YYYY>/, and add it to the
search index incrementally (items + FTS + meaning vector + look vector) — no full rebuild. Used by auto-filing and by the review queue."""
import os, re, sys, json, shutil, sqlite3, importlib, datetime as dt
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.config import load
from core import autotag, ingest

CFG = load(); D = CFG['data']; LIB = CFG['library']; PFX = CFG.get('ingest', {}).get('id_prefix', 'BR')

def slug(s, n=40): return re.sub(r'[^a-z0-9]+', '-', (s or '').lower()).strip('-')[:n]
def words(s): return re.sub(r'[_\-/]+', ' ', re.sub(r'^\d+_', '', s or '')).lower()
def season(m): return {12: 'winter', 1: 'winter', 2: 'winter', 3: 'spring', 4: 'spring', 5: 'spring', 6: 'summer', 7: 'summer', 8: 'summer'}.get(m, 'fall')
def tod(h): return 'night' if h < 5 or h >= 21 else 'morning' if h < 11 else 'midday' if h < 16 else 'evening'

def adapters():
    return [importlib.import_module(f"adapters.{a['type']}") for a in CFG.get('adapters', [])]

def next_id(db):
    n = db.execute("select max(cast(substr(id, ?) as integer)) from items where id like ?", (len(PFX) + 2, PFX + '-%')).fetchone()[0] or 0
    for ad in adapters():
        if hasattr(ad, 'max_id'): n = max(n, ad.max_id(PFX, a_opts(ad)))
    return n + 1

def a_opts(mod):
    return next(a for a in CFG['adapters'] if a['type'] == mod.__name__.split('.')[-1])

def make_filer(DB, LOCK, reload_idx):
    def filer(rec, decision):
        v = rec['vision']; folder = decision['folder']; category, sub = (folder.split('/', 1) + [''])[:2]
        when = dt.datetime.fromisoformat(rec['date']); ext = os.path.splitext(rec['path'])[1].lower()
        labels = [l[0] for l in (v.get('labels') or [])[:3]]; shot = decision.get('shot') or (', '.join(labels) if labels else os.path.splitext(rec['inbox'])[0])
        with LOCK:
            i = next_id(DB); iid = f'{PFX}-{i:04d}'
            name = f"{iid}_{slug(words(category))}_{slug(shot)}_{rec['light']}_{when:%Y-%m}{ext}"
            dst_dir = os.path.join(LIB, rec['kind'], category, sub, f'{when:%Y}'); os.makedirs(dst_dir, exist_ok=True); dst = os.path.join(dst_dir, name)
            (shutil.copy2 if rec.get('keep_source') else shutil.move)(rec['path'], dst)   # backup copies are copied, never moved away
            if os.path.exists(f"{ingest.QT}/{rec['key']}.jpg"): shutil.copy(f"{ingest.QT}/{rec['key']}.jpg", f'{D}/thumbs/{iid}.jpg')
            pb = rec['probe']; chapter = decision.get('chapter') or ''
            how = decision.get('how', 'auto'); conf = decision.get('conf')
            notes = f"filed by local auto-tagger ({how}{', confidence %.2f' % conf if conf is not None else ''})"
            tags = ', '.join(x.replace('-', ' ') for x in rec.get('ideas', []))
            row = dict(id=iid, name=name, rel=os.path.relpath(dst, LIB), path=dst, kind=rec['kind'], category=category, sub=sub, chapter=chapter,
                       year=f'{when:%Y}', date=rec['date'], month=f'{when:%Y-%m}', season=season(when.month), tod=tod(when.hour), light=rec['light'], framing='', move='',
                       mood='', beat='', quality=rec['quality'], him=0, faces=rec.get('faces', 0), place='', area='', lat=None, lon=None, orient=rec['orient'], w=pb['w'], h=pb['h'],
                       fps=pb['fps'], dur=pb['dur'], audio=int(pb['audio']), size=os.path.getsize(dst), cloud=0, drive='', shot=shot, tags=tags, notes=notes,
                       labels=rec['labels'], ocr=rec['ocr'], used='')
            cols = list(row.keys())
            DB.execute(f'INSERT OR REPLACE INTO items ({",".join(cols)}) VALUES ({",".join("?" * len(cols))})', [row[c] for c in cols])
            body = ' '.join(str(x) for x in (shot, notes, words(category), words(sub), words(chapter), tags, rec['light'], row['season'], row['tod'], rec['labels'],
                                              'people person' if rec.get('faces') else '', rec['kind'].lower(), row['year']) if x)
            DB.execute('INSERT INTO fts (id, body, ocr) VALUES (?,?,?)', (iid, body, rec['ocr']))
            DB.commit()
            # vectors: append, save, reload
            mv = autotag.embed_lines([re.sub(r'\s+', ' ', f"{shot}. {words(sub)} {words(category)}. {rec['labels']}")[:450]])[0]
            lv = np.array(v.get('print') or [], dtype=np.float32)
            if len(lv) != 768: lv = np.zeros(768, dtype=np.float32)
            M = np.load(f'{D}/vectors.npy'); Lk = np.load(f'{D}/look.npy'); ids = json.load(open(f'{D}/vector_ids.json'))
            np.save(f'{D}/vectors.npy', np.vstack([M, mv[None, :]])); np.save(f'{D}/look.npy', np.vstack([Lk, lv[None, :]])); ids.append(iid)
            json.dump(ids, open(f'{D}/vector_ids.json', 'w'))
            open(f'{D}/vision.jsonl', 'a').write(json.dumps({'id': iid, 'labels': v.get('labels', []), 'text': v.get('text', ''), 'faces': v.get('faces', 0), 'print': v.get('print', [])}) + '\n')
            for ad in adapters():
                if hasattr(ad, 'after_file'): ad.after_file(dict(row, key=rec['inbox']), rec, a_opts(ad))
        reload_idx()
        return row
    return filer
