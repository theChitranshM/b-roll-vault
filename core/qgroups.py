"""Review-queue grouping: items that look alike (Apple Vision look-vector cosine similarity, boosted when shot close in time)
are shown as one card, with the members' folder probabilities pooled (averaged) into one set of top-3 suggestions.
Pure numpy; no AI calls. Config: ingest.group_sim (threshold, default 0.8)."""
import json, os, datetime as dt
import numpy as np

def _t(s):
    try: return dt.datetime.fromisoformat(s)
    except Exception: return None

def time_boost(a, b):
    """Added to cosine similarity: shot minutes apart > same day > next day."""
    ta, tb = _t(a), _t(b)
    if not ta or not tb: return 0.0
    gap = abs((ta - tb).total_seconds())
    return 0.06 if gap <= 1800 else 0.03 if ta.date() == tb.date() else 0.01 if gap <= 86400 * 1.5 else 0.0

def cluster(items, vecs, thr=0.8):
    """items: queue records; vecs: list of 768-d look vectors (or None). Average-linkage clustering → list of lists of indices (biggest first)."""
    n = len(items); ok = [i for i in range(n) if vecs[i] is not None]
    S = np.zeros((n, n), dtype=np.float32)
    if ok:
        V = np.array([vecs[i] for i in ok], dtype=np.float32); V /= np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-9); C = V @ V.T
        for a, i in enumerate(ok):
            for b, j in enumerate(ok): S[i, j] = C[a, b] + time_boost(items[i].get('date'), items[j].get('date')) if i != j else 1.0
    groups = [[i] for i in range(n)]
    while True:
        best, bi, bj = thr, -1, -1
        for x in range(len(groups)):
            if groups[x][0] not in ok: continue
            for y in range(x + 1, len(groups)):
                if groups[y][0] not in ok: continue
                m = float(np.mean([S[i, j] for i in groups[x] for j in groups[y]]))
                if m >= best: best, bi, bj = m, x, y
        if bi < 0: break
        groups[bi] += groups[bj]; del groups[bj]
    for g in groups: g.sort(key=lambda i: items[i].get('date') or '')
    return sorted(groups, key=lambda g: (-len(g), items[g[0]].get('date') or ''))

def pool(members, n=3):
    """Average the members' folder probabilities → top-n [{folder, p}]; a rule hit on any member shows first, labelled 'rule: …' by the UI."""
    acc = {}
    for m in members:
        pr = m.get('probs') or {x['folder']: x['p'] for x in m.get('suggest', []) if not x.get('rule')}
        for f, p in pr.items(): acc[f] = acc.get(f, 0.0) + p / len(members)
    out = [{'folder': f, 'p': round(p, 3)} for f, p in sorted(acc.items(), key=lambda kv: -kv[1])]
    rules = {}
    for m in members:
        for x in m.get('suggest', []):
            if x.get('rule'): rules.setdefault(x['folder'], x['rule'])
    first = [{'folder': f, 'p': 1.0, 'rule': r} for f, r in rules.items()]
    return (first + [x for x in out if x['folder'] not in rules])[:n]

def build(items, load_vec, thr=0.8, split=()):
    """→ [{keys, size, suggest, conf, date_from, date_to}]. Items in `split` stay single cards."""
    sp = set(split); idx = [i for i, it in enumerate(items) if it['key'] not in sp]
    sub = [items[i] for i in idx]; vecs = [load_vec(it) for it in sub]
    gs = [[idx[k] for k in g] for g in cluster(sub, vecs, thr)] + [[i] for i, it in enumerate(items) if it['key'] in sp]
    out = []
    for g in gs:
        mem = [items[i] for i in g]; ds = sorted(m.get('date', '') for m in mem)
        out.append({'keys': [m['key'] for m in mem], 'size': len(mem), 'suggest': pool(mem), 'conf': round(float(np.mean([m.get('conf', 0) for m in mem])), 2), 'date_from': ds[0], 'date_to': ds[-1]})
    return sorted(out, key=lambda x: (-x['size'], x['date_from']))
