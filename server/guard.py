"""Request guards for the Vault server. Stdlib only, no side effects, so they can be tested without the library.

The server binds to 127.0.0.1 and ::1, but a web page open in your browser can still reach it. These checks stop that:
- Host must be this machine (blocks DNS rebinding).
- A POST must be JSON and, when the browser says where it came from, from the Vault page itself (blocks cross-site forms).
- GETs that run a Mac command (reveal, open) refuse a cross-site request.
- Static files are served only from inside their own folder (blocks ../ paths)."""
import os

ACTION_GETS = ('/api/reveal/', '/api/open/')


def hosts(port):
    return {f'localhost:{port}', f'127.0.0.1:{port}', f'[::1]:{port}'}


def origins(port):
    return {f'http://{h}' for h in hosts(port)}


def check(method, path, headers, port):
    """Return None when the request may go ahead, or a short reason to refuse it with 403."""
    get = lambda k: (headers.get(k) or '').strip()
    host = get('Host').lower()
    if host not in hosts(port):
        return 'host'
    origin = get('Origin')
    if origin and origin not in origins(port):
        return 'origin'
    site = get('Sec-Fetch-Site').lower()
    if method == 'POST':
        if get('Content-Type').split(';')[0].strip().lower() != 'application/json':
            return 'content-type'
        if site == 'cross-site':
            return 'cross-site'
    if method == 'GET' and path.startswith(ACTION_GETS) and site in ('cross-site', 'same-site'):
        return 'cross-site'
    return None


def inside(base, rel):
    """Join rel onto base and return the real path only if it stays inside base (never base itself); otherwise None."""
    base_real = os.path.realpath(base)
    full = os.path.realpath(os.path.join(base_real, rel.lstrip('/')))
    if full.startswith(base_real + os.sep):
        return full
    return None
