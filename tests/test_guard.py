import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server'))
import guard

P = 8787
OK = {'Host': 'localhost:8787'}
JSON = {'Host': 'localhost:8787', 'Content-Type': 'application/json', 'Origin': 'http://localhost:8787', 'Sec-Fetch-Site': 'same-origin'}


class Check(unittest.TestCase):
    def test_page_requests_pass(self):
        self.assertIsNone(guard.check('GET', '/api/search', OK, P))
        self.assertIsNone(guard.check('GET', '/api/search', {'Host': '127.0.0.1:8787'}, P))
        self.assertIsNone(guard.check('GET', '/api/search', {'Host': '[::1]:8787'}, P))
        self.assertIsNone(guard.check('POST', '/api/ops/rebuild-index', JSON, P))
        self.assertIsNone(guard.check('POST', '/api/kit', dict(JSON, **{'Content-Type': 'application/json; charset=utf-8'}), P))
        self.assertIsNone(guard.check('GET', '/api/open/abc', dict(OK, **{'Sec-Fetch-Site': 'same-origin'}), P))

    def test_curl_without_browser_headers_passes(self):
        self.assertIsNone(guard.check('POST', '/api/note', {'Host': 'localhost:8787', 'Content-Type': 'application/json'}, P))
        self.assertIsNone(guard.check('GET', '/api/reveal/abc', OK, P))

    def test_dns_rebinding_refused(self):
        self.assertEqual(guard.check('GET', '/api/search', {'Host': 'evil.example:8787'}, P), 'host')
        self.assertEqual(guard.check('GET', '/api/search', {}, P), 'host')
        self.assertEqual(guard.check('GET', '/api/search', {'Host': 'localhost:9999'}, P), 'host')

    def test_cross_site_post_refused(self):
        form = {'Host': 'localhost:8787', 'Content-Type': 'text/plain', 'Origin': 'https://evil.example', 'Sec-Fetch-Site': 'cross-site'}
        self.assertEqual(guard.check('POST', '/api/ops/rebuild-index', form, P), 'origin')
        self.assertEqual(guard.check('POST', '/api/export', dict(JSON, **{'Content-Type': 'text/plain'}), P), 'content-type')
        self.assertEqual(guard.check('POST', '/api/export', dict(JSON, **{'Content-Type': 'application/x-www-form-urlencoded'}), P), 'content-type')
        no_origin = {'Host': 'localhost:8787', 'Content-Type': 'application/json', 'Sec-Fetch-Site': 'cross-site'}
        self.assertEqual(guard.check('POST', '/api/export', no_origin, P), 'cross-site')

    def test_cross_site_action_get_refused(self):
        img = {'Host': 'localhost:8787', 'Sec-Fetch-Site': 'cross-site'}
        self.assertEqual(guard.check('GET', '/api/open/abc', img, P), 'cross-site')
        self.assertEqual(guard.check('GET', '/api/reveal/abc', img, P), 'cross-site')
        self.assertIsNone(guard.check('GET', '/thumb/abc', img, P))   # plain reads stay open to the page's own img tags


class Inside(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, 'web'))
        open(os.path.join(self.d, 'web', 'app.js'), 'w').write('x')
        open(os.path.join(self.d, 'secret.txt'), 'w').write('x')
        self.web = os.path.join(self.d, 'web')

    def test_inside_paths(self):
        self.assertEqual(guard.inside(self.web, 'app.js'), os.path.realpath(os.path.join(self.web, 'app.js')))
        self.assertEqual(guard.inside(self.web, '/app.js'), os.path.realpath(os.path.join(self.web, 'app.js')))

    def test_escapes_refused(self):
        for rel in ('../secret.txt', '../../etc/passwd', 'a/../../secret.txt', '/../secret.txt', '..', ''):
            self.assertIsNone(guard.inside(self.web, rel), rel)

    def test_symlink_out_refused(self):
        os.symlink(os.path.join(self.d, 'secret.txt'), os.path.join(self.web, 'link.txt'))
        self.assertIsNone(guard.inside(self.web, 'link.txt'))


if __name__ == '__main__':
    unittest.main()
