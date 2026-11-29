"""Scan a library folder for photos and videos. Works on any folder (local or a cloud-synced one such as Google Drive for
desktop; cloud files are never downloaded). Category = first folder level, sub = the rest; year folders are recognised.
Date: from the file name if it has one, else Spotlight's content date (local files), else the modified time."""
import os, re, json, hashlib, subprocess, datetime as dt

PHOTO = {'.jpg', '.jpeg', '.png', '.heic', '.heif', '.webp', '.gif', '.tif', '.tiff', '.dng', '.raw', '.cr2', '.nef', '.arw'}
VIDEO = {'.mov', '.mp4', '.m4v', '.avi', '.mkv', '.mts', '.3gp', '.webm', '.lrv'}
DATALESS = 0x40000000   # macOS SF_DATALESS: cloud placeholder, content not on disk

NAME_DATE = [(re.compile(r'(20\d{2}|19\d{2})[-_]?(\d{2})[-_]?(\d{2})[ _T-]?(\d{2})[-_:]?(\d{2})[-_:]?(\d{2})'), 6),
             (re.compile(r'(20\d{2}|19\d{2})-(\d{2})-(\d{2})'), 3), (re.compile(r'_(20\d{2}|19\d{2})-(\d{2})(?:\.|_|$)'), 2)]

def date_from_name(name):
    for rx, n in NAME_DATE:
        m = rx.search(name)
        if not m: continue
        g = [int(x) for x in m.groups()]
        try:
            if n == 6: return dt.datetime(*g)
            if n == 3: return dt.datetime(*g)
            return dt.datetime(g[0], g[1], 1)
        except ValueError: continue
    return None

def spotlight(paths):
    """Creation dates for local (non-cloud) files, batched."""
    out = {}
    for i in range(0, len(paths), 200):
        b = paths[i:i + 200]
        r = subprocess.run(['mdls', '-raw', '-nullMarker', '', '-name', 'kMDItemContentCreationDate'] + b, capture_output=True, text=True)
        for p, v in zip(b, r.stdout.split('\0')):
            try: out[p] = dt.datetime.strptime(v.strip()[:19], '%Y-%m-%d %H:%M:%S')
            except ValueError: pass
    return out

def item_id(rel): return 'V' + hashlib.sha1(rel.encode()).hexdigest()[:10]

def scan(root, exclude=(), skip=(r'_orig\.',)):
    rows, local = [], []
    skip = [re.compile(x) for x in skip]
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith('.') and x not in exclude)
        for f in sorted(files):
            ext = os.path.splitext(f)[1].lower()
            if f.startswith('.') or (ext not in PHOTO and ext not in VIDEO) or any(x.search(f) for x in skip): continue   # e.g. original half of an edited pair
            p = os.path.join(d, f); rel = os.path.relpath(p, root)
            try: st = os.stat(p)
            except OSError: continue
            parts = [x for x in os.path.dirname(rel).split(os.sep) if x and x not in ('Videos', 'Photos')]
            year = next((x for x in parts if re.fullmatch(r'(19|20)\d{2}', x)), '')
            parts = [x for x in parts if x != year]
            cloud = bool(st.st_flags & DATALESS)
            rows.append({'id': item_id(rel), 'path': p, 'rel': rel, 'name': f, 'kind': 'Videos' if ext in VIDEO else 'Photos',
                         'category': parts[0] if parts else '', 'sub': '/'.join(parts[1:]), 'size': st.st_size, 'cloud': cloud,
                         'mtime': dt.datetime.fromtimestamp(st.st_mtime), 'folder_year': year})
            if not cloud: local.append(p)
    sp = spotlight(local)
    for r in rows:
        d = date_from_name(r['name']) or sp.get(r['path']) or r['mtime']
        if r['folder_year'] and str(d.year) != r['folder_year'] and not date_from_name(r['name']):
            d = d.replace(year=int(r['folder_year']))
        r['date'] = d.isoformat(timespec='seconds'); del r['mtime']
    return rows

if __name__ == '__main__':
    import sys
    rows = scan(os.path.expanduser(sys.argv[1]))
    print(len(rows), 'files;', sum(r['cloud'] for r in rows), 'in the cloud'); print(json.dumps(rows[:2], indent=1, default=str))
