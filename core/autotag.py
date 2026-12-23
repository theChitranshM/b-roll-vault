"""Local auto-tagger: sort new footage with NO AI calls, by learning from items you already sorted.
Inputs per item (all on-device): Apple Vision look vector (768) + sentence embedding of "Vision labels + text in image" (512)
+ a few cheap cues (faces, hour of day, video/photo, orientation). Model: multinomial logistic regression (numpy) for folder
(category/sub), category and chapter. Your corrections (data/corrections.jsonl) override the old labels, so it improves as you use it.
Decision per new item: confident → auto-file; otherwise → review queue with the top-3 suggestions.
Also: quality (blur / too dark / black frame) from the thumbnail, light from brightness, content ideas from phrases (config "ideas").
CLI:  python -m core.autotag train    |    python -m core.autotag eval [first-held-out-id]"""
import os, sys, json, re, subprocess, collections, datetime as dt
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.config import load

CFG = load(); D = CFG['data']; TOOLS = os.path.join(CFG['root'], 'tools')
MODEL = os.path.join(D, 'model.npz'); META = os.path.join(D, 'model.json'); CORR = os.path.join(D, 'corrections.jsonl')
AUTO_CATEGORY_CONF = CFG.get('ingest', {}).get('auto_conf', 0.5)     # fraction of probability on the top category needed to file silently

def vtext(v):
    labels = ', '.join(l[0] for l in (v.get('labels') or [])[:8]); ocr = (v.get('text') or '')[:200]
    return re.sub(r'\s+', ' ', f'{labels}. {ocr}').strip()

def embed_lines(lines):
    out = subprocess.run([f'{TOOLS}/embed'], input='\n'.join(lines) + '\n', capture_output=True, text=True).stdout.split('\n')
    M = np.zeros((len(lines), 512), dtype=np.float32)
    for i, l in enumerate(out[:len(lines)]):
        if l.strip(): M[i] = np.array(l.split(), dtype=np.float32)
    return M / np.maximum(np.linalg.norm(M, axis=1, keepdims=True), 1e-9)

def load_vision():
    have = {}; p = os.path.join(D, 'vision.jsonl')
    if os.path.exists(p):
        for l in open(p):
            try: x = json.loads(l); have[x['id']] = x
            except Exception: pass
    return have

def cues(it, v):
    try: h = int(it['date'][11:13])
    except Exception: h = 12
    return [min(v.get('faces', 0), 4) / 4, np.sin(2 * np.pi * h / 24), np.cos(2 * np.pi * h / 24),
            1.0 if it.get('kind') == 'Videos' else 0.0, 1.0 if it.get('orient') == 'vertical' else 0.0]

def features(rows, vision):
    L = np.array([vision[r['id']]['print'] for r in rows], dtype=np.float32)
    T = embed_lines([vtext(vision[r['id']]) for r in rows])
    E = np.array([cues(r, vision[r['id']]) for r in rows], dtype=np.float32)
    return np.hstack([L, T, E]).astype(np.float32)

def corrections():
    c = {}
    if os.path.exists(CORR):
        for l in open(CORR):
            try: x = json.loads(l); c[x['id']] = x
            except Exception: pass
    return c

def softmax(Z): Z = Z - Z.max(1, keepdims=True); P = np.exp(Z); return P / P.sum(1, keepdims=True)

def fit_lr(X, y, epochs=300, lr=0.5, l2=1e-4):
    classes = sorted(set(y)); idx = {c: k for k, c in enumerate(classes)}
    Y = np.zeros((len(y), len(classes)), dtype=np.float32); Y[np.arange(len(y)), [idx[v] for v in y]] = 1
    W = np.zeros((X.shape[1], len(classes)), dtype=np.float32); b = np.zeros(len(classes), dtype=np.float32); m = np.zeros_like(W)
    for _ in range(epochs):
        P = softmax(X @ W + b); G = X.T @ (P - Y) / len(X) + l2 * W; m = 0.9 * m + G; W -= lr * m; b -= lr * (P - Y).mean(0)
    return classes, W, b

def train(items, vision, exclude=(), save=True):
    corr = corrections()
    rows = [r for r in items if r['id'] not in exclude and r['id'] in vision and len(vision[r['id']].get('print') or []) == 768
            and (r.get('category') or r['id'] in corr)]
    X = features(rows, vision); heads = {}
    def lab(r, key):
        c = corr.get(r['id'])
        if c and c.get(key): return c[key]
        return {'folder': f"{r['category']}/{r['sub']}", 'category': r['category'], 'chapter': r.get('chapter', '')}[key]
    for key in ('folder', 'category', 'chapter'):
        classes, W, b = fit_lr(X, [lab(r, key) for r in rows]); heads[key] = (classes, W, b)
    if save:
        np.savez(MODEL, **{f'{k}_W': v[1] for k, v in heads.items()}, **{f'{k}_b': v[2] for k, v in heads.items()})
        json.dump({'classes': {k: v[0] for k, v in heads.items()}, 'n': len(rows), 'corrections': len(corr),
                   'trained': dt.datetime.now().isoformat(timespec='seconds')}, open(META, 'w'))
    return Model(heads, len(rows))

class Model:
    def __init__(self, heads, n): self.heads, self.n = heads, n
    @staticmethod
    def load():
        if not os.path.exists(MODEL): return None
        z = np.load(MODEL); m = json.load(open(META))
        return Model({k: (m['classes'][k], z[f'{k}_W'], z[f'{k}_b']) for k in m['classes']}, m['n'])
    def predict(self, rows, vision):
        """→ list of dicts: folder/category/chapter + conf + top-3 folder suggestions."""
        X = features(rows, vision); out = []
        P = {k: softmax(X @ W + b) for k, (c, W, b) in self.heads.items()}
        for i, r in enumerate(rows):
            cats, cp = self.heads['category'][0], P['category'][i]; ci = int(cp.argmax()); category = cats[ci]
            folders = self.heads['folder'][0]; fp = P['folder'][i].copy()
            for j, f in enumerate(folders):   # best sub-folder must belong to the chosen category
                if f.split('/')[0] != category: fp[j] = 0
            order = np.argsort(-P['folder'][i])[:3]; top3 = [{'folder': folders[j], 'p': float(P['folder'][i][j])} for j in order]
            fi = int(fp.argmax()); chs, hp = self.heads['chapter'][0], P['chapter'][i]
            out.append({'id': r['id'], 'category': category, 'category_conf': float(cp[ci]), 'folder': folders[fi], 'chapter': chs[int(hp.argmax())],
                        'chapter_conf': float(hp.max()), 'top3': top3, 'auto': bool(cp[ci] >= AUTO_CATEGORY_CONF),
                        'probs': {folders[j]: round(float(P['folder'][i][j]), 4) for j in np.argsort(-P['folder'][i])[:12]}})   # kept so a group can pool its members' probabilities
        return out

# ---- text rules: config "rules": [{"match": "regex or a|b|c", "folder": "category/sub", "chapter": "optional", "idea": "optional"}] ----
def rule_hay(labels, ocr, name):
    """What rules are matched against: Vision labels + text read in the image + the file name."""
    return re.sub(r'\s+', ' ', f'{labels} {ocr} {os.path.splitext(name or "")[0]}')

def match_rules(hay, rules=None):
    """→ list of {label, folder, chapter, idea} for every rule whose pattern (case-insensitive regex; plain keywords work too) matches."""
    hits = []
    for r in (CFG.get('rules', []) if rules is None else rules):
        if not r.get('match') or not r.get('folder'): continue
        try: ok = re.search(r['match'], hay, re.I)
        except re.error: ok = any(k.strip() and k.strip().lower() in hay.lower() for k in re.split(r'[|,]', r['match']))
        if ok: hits.append({'label': r['match'] if len(r['match']) <= 40 else r['match'][:37] + '...', 'folder': r['folder'].strip('/'), 'chapter': r.get('chapter', ''), 'idea': r.get('idea', '')})
    return hits

def with_rules(p, hits):
    """Merge rule hits into a model prediction (p may be None when there is no model). A hit is confident: it files by itself
    when its confidence reaches the auto threshold. The rule shows first among the suggestions, labelled."""
    if not hits: return p
    h = hits[0]; p = dict(p or {'top3': [], 'probs': {}, 'chapter': '', 'category_conf': 0.0}); conf = max(1.0, AUTO_CATEGORY_CONF)
    rule_s = [{'folder': x['folder'], 'p': 1.0, 'rule': x['label']} for x in hits][:3]
    seen = {x['folder'] for x in rule_s}
    p.update(folder=h['folder'], category=h['folder'].split('/')[0], category_conf=conf, auto=conf >= AUTO_CATEGORY_CONF, how='rule', rule=h['label'],
             chapter=h['chapter'] or p.get('chapter', ''), top3=(rule_s + [x for x in p.get('top3', []) if x['folder'] not in seen])[:3])
    return p

EDIT_TEXT = 30    # letters read across a clip's frames; raw takes to camera read about 0 to 10

def ask_if_edited(p, rec):
    """A video with a face and a lot of on-screen text is usually a finished edit (captions, graphics), not footage.
    It is never filed by itself: it waits in the review queue, where "not b-roll" sets it aside."""
    if p and p['auto'] and rec.get('kind') == 'Videos' and rec.get('faces') and len((rec.get('ocr') or '').strip()) >= EDIT_TEXT:
        return dict(p, auto=False)
    return p

# ---- cheap per-item facts from the thumbnail ----
def metrics(path):
    """(sharpness, mean brightness) from a 64x64 gray version of the thumbnail."""
    try:
        raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', path, '-vf', 'scale=64:64,format=gray', '-f', 'rawvideo', '-'], capture_output=True, timeout=20).stdout
        g = np.frombuffer(raw, dtype=np.uint8).reshape(64, 64).astype(np.float32)
        lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
        return float(lap.var()), float(g.mean())
    except Exception: return 0.0, 0.0

def quality(sharp, bright):
    if bright < 18: return 'poor'          # black / lens covered
    if sharp < 6 or bright < 30: return 'ok'
    return 'good'

def light(bright, vote=''):
    return 'low' if bright < 45 else (vote or ('interior' if bright < 110 else 'day'))

def ideas_for(v, text_vec=None):
    """Content-idea tags: config "ideas": [{"name":..., "keywords":[...], "phrases":[...]}], matched on Vision labels + text in image."""
    hay = vtext(v).lower(); out = []
    for idea in CFG.get('ideas', []):
        if any(k.lower() in hay for k in idea.get('keywords', [])): out.append(idea['name'])
    return out

def evaluate(split_id=None):
    """Hold back the newest 3% (or everything from split_id on) and measure on it."""
    import sqlite3
    db = sqlite3.connect(os.path.join(D, 'vault.db')); db.row_factory = sqlite3.Row
    items = [dict(r) for r in db.execute('select * from items')]; vision = load_vision()
    split_id = split_id or sorted(it['id'] for it in items)[int(len(items) * 0.97)]
    test = [it for it in items if it['id'] >= split_id and it['id'] in vision and it.get('category')]
    m = train(items, vision, exclude={t['id'] for t in test}, save=False); P = m.predict(test, vision)
    n = len(test); cat = np.array([p['category'] == t['category'] for p, t in zip(P, test)]); fol = np.array([p['folder'] == f"{t['category']}/{t['sub']}" for p, t in zip(P, test)])
    chap = np.array([p['chapter'] == t['chapter'] for p, t in zip(P, test)])
    top3 = np.mean([f"{t['category']}/{t['sub']}" in [x['folder'] for x in p['top3']] for p, t in zip(P, test)])
    conf = np.array([p['category_conf'] for p in P]); auto = np.array([p['auto'] for p in P])
    print(f'trained on {m.n} items, tested on {n} newer items the model never saw')
    print(f'overall: category {cat.mean():.0%} · exact folder {fol.mean():.0%} (top-3 {top3:.0%}) · chapter {chap.mean():.0%}')
    for cut in (0.4, 0.5, 0.62, 0.75):
        a = conf >= cut
        if a.any(): print(f'  confidence ≥ {cut}: files {a.mean():.0%} of items on its own · category right {cat[a].mean():.0%} · chapter right {chap[a].mean():.0%}')
    print(f'auto-filed at the chosen line ({AUTO_CATEGORY_CONF}): {auto.mean():.0%} of items · category right {cat[auto].mean() if auto.any() else 0:.0%} · chapter right {chap[auto].mean() if auto.any() else 0:.0%}')
    json.dump({'train': m.n, 'test': n, 'category': float(cat.mean()), 'folder': float(fol.mean()), 'folder_top3': float(top3), 'chapter': float(chap.mean()),
               'auto_share': float(auto.mean()), 'auto_category': float(cat[auto].mean()) if auto.any() else 0, 'auto_conf': AUTO_CATEGORY_CONF,
               'label_noise_note': 'near-identical shots were filed into the same folder only 49% of the time by the original AI taggers'},
              open(os.path.join(D, 'autotag_eval.json'), 'w'), indent=1)

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'eval'
    if cmd == 'eval': evaluate(*(sys.argv[2:3]))
    if cmd == 'train':
        import sqlite3
        db = sqlite3.connect(os.path.join(D, 'vault.db')); db.row_factory = sqlite3.Row
        m = train([dict(r) for r in db.execute('select * from items')], load_vision()); print('trained on', m.n, 'items; saved', MODEL)
