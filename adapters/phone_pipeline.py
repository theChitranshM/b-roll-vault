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
