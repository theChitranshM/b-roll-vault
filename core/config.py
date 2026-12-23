"""Config: config.json (yours, git-ignored) over config.example.json (defaults). Paths may use ~."""
import json, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def load():
    cfg = json.load(open(os.path.join(ROOT, 'config.example.json')))
    p = os.path.join(ROOT, 'config.json')
    if os.path.exists(p): cfg.update(json.load(open(p)))
    if os.environ.get('VAULT_CONFIG'): cfg.update(json.loads(os.environ['VAULT_CONFIG']))   # tests / alternate libraries
    for k in ('library', 'export_dir'): cfg[k] = os.path.expanduser(cfg[k])
    d = os.path.expanduser(cfg['data']); cfg['data'] = d if os.path.isabs(d) else os.path.join(ROOT, d)
    os.makedirs(os.path.join(cfg['data'], 'thumbs'), exist_ok=True)
    cfg['root'] = ROOT
    for a in cfg.get('adapters', []):
        if a['type'] != 'phone_pipeline': continue
        a.setdefault('tools', os.path.join(ROOT, 'tools', 'phone'))
        if 'workdir' not in a: a['workdir'] = os.path.join(cfg['data'], 'phone'); os.makedirs(a['workdir'], exist_ok=True)
    return cfg
