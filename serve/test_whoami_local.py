"""serve/test_whoami_local.py - D.L. AI: /api/whoami gives the API key to the web app opened on the server's own PC
(loopback, no proxy header, Host 127.0.0.1 / localhost / [::1], Sec-Fetch-Site same-origin), and to nothing else
(against the mock engine; no GPU).

    python -m unittest serve.test_whoami_local -v
"""
from __future__ import annotations

import http.client
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from serve import server  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = "test-key-for-whoami"


class WhoamiLocal(unittest.TestCase):
    def setUp(self):
        tok = server.ByteTokenizer()
        self.svc = server.Service(server.MockEngine(tok, "</think>\n\nok", max_context=4096), tok,
                                  ChatTemplate(ROOT / "serve/chat_template.jinja"))
        self.svc.api_key = KEY
        self.httpd = server.serve(self.svc, port=0)
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def who(self, **headers):
        h = {"Host": f"127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"}
        h.update({k.replace("_", "-"): v for k, v in headers.items() if v is not None})
        for k in [k for k, v in headers.items() if v is None]:
            h.pop(k.replace("_", "-"), None)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.putrequest("GET", "/api/whoami", skip_host=True)
            for k, v in h.items():
                c.putheader(k, v)
            c.endheaders()
            r = c.getresponse()
            return json.loads(r.read()), r.getheader("Cache-Control")
        finally:
            c.close()

    def test_the_page_on_this_pc_gets_the_key(self):
        body, cache = self.who()
        self.assertEqual(body, {"auth": "local", "key": KEY})
        self.assertEqual(cache, "no-store")
        self.assertEqual(self.who(Host=f"localhost:{self.port}")[0]["auth"], "local")
        self.assertEqual(self.who(Host=f"[::1]:{self.port}")[0]["auth"], "local")
        self.assertEqual(self.who(Origin=f"http://127.0.0.1:{self.port}")[0]["auth"], "local")

    def test_a_page_with_the_key_is_not_given_it_again(self):
        self.assertEqual(self.who(Authorization=f"Bearer {KEY}")[0], {"auth": "key"})

    def test_nothing_else_gets_it(self):
        for name, headers in (
                ("another site", {"Sec_Fetch_Site": "cross-site"}),
                ("a same-site page", {"Sec_Fetch_Site": "same-site"}),
                ("no browser", {"Sec_Fetch_Site": None}),
                ("a rebound name", {"Host": f"evil.example:{self.port}"}),
                ("the LAN address", {"Host": f"192.0.2.10:{self.port}"}),
                ("the tunnel", {"CF_Connecting_IP": "198.51.100.7"}),
                ("a proxy", {"X_Forwarded_For": "198.51.100.7"}),
                ("a foreign Origin", {"Origin": "https://evil.example"}),
                ("a wrong key", {"Authorization": "Bearer nope"})):
            body = self.who(**headers)[0]
            if name == "a wrong key":            # the page on this PC with an old key: it gets the right one
                self.assertEqual(body["auth"], "local", name)
                continue
            self.assertEqual(body, {"auth": "required"}, name)

    def test_no_key_configured(self):
        self.svc.api_key = None
        self.assertEqual(self.who()[0], {"auth": "none"})


if __name__ == "__main__":
    unittest.main()
