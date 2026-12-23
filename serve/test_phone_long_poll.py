"""The phone's pending request as a long poll (`?wait=N`): the app's background relay asked every 2 s and the page every
1.5 s, also with nothing to do; with wait the server holds the request until a call is waiting, the PC's clipboard
changed or N s passed (at most PHONE_LONG_POLL_MAX_S), and keeps the phone's heartbeat fresh meanwhile.  Without wait
the answer is at once, as before (an older app).

Run from the repo root: python -m unittest serve.test_phone_long_poll
"""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serve.server as server  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402
from serve.server import ByteTokenizer, MockEngine, Service, serve  # noqa: E402


_MUSIC = []


def setUpModule():
    """The phone's heartbeat starts the music sync (serve/ray_music.py): every test here gets a throwaway music manager, so
    none reaches ~/Music, its trash or the real two-way sync state (with that state, a heartbeat queued a real
    `phone_music_files` call that a test then read as its own)."""
    tmp = tempfile.TemporaryDirectory()
    music = Path(tmp.name)
    patch = mock.patch.object(server.ray_music, "MUSIC_MANAGER", server.ray_music.MusicManager(
        music_dir=music / "Music", config_dir=music / "config", state_dir=music / "state"))
    patch.start()
    _MUSIC[:] = [patch, tmp]


def tearDownModule():
    patch, tmp = _MUSIC
    patch.stop()
    tmp.cleanup()


ROOT = Path(__file__).resolve().parents[1]
KEY = "phone-test-key"  # scan-secrets: fake-fixtures


class PendingLongPoll(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tok = ByteTokenizer()
        cls.svc = Service(MockEngine(tok, "ok", max_context=4096), tok, ChatTemplate(ROOT / "serve/chat_template.jinja"))
        cls.svc.api_key = KEY
        cls.httpd = serve(cls.svc, port=0)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        server.PHONE_BRIDGE = server.PhoneBridge()           # a fresh relay for each test
        server.PHONE_BRIDGE.LONG_POLL_TICK_S = 0.2           # the tests' waits are short
        self.klipper = mock.patch.object(server, "phone_clipboard_from_klipper", return_value=False)
        self.klipper.start()
        self.addCleanup(self.klipper.stop)

    def pending(self, query="", path=server.PHONE_PENDING_PATH):
        req = urllib.request.Request(self.base + path + query, headers={"Authorization": f"Bearer {KEY}"})
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read()), time.monotonic() - t0

    def enqueue_later(self, delay, tool="phone_get_battery"):
        out = {}

        def run():
            time.sleep(delay)
            out["result"] = server.PHONE_BRIDGE.enqueue_call(tool, {}, timeout=5)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t, out

    def test_without_wait_the_answer_is_at_once(self):
        for path in (server.PHONE_PENDING_PATH, "/api/phone/tool/pending"):
            data, took = self.pending(path=path)
            self.assertIsNone(data["pending"])
            self.assertLess(took, 0.5, path)

    def test_a_call_enqueued_during_the_wait_is_answered_at_once(self):
        self.pending()                                       # the phone is seen, so enqueue_call accepts calls
        t, out = self.enqueue_later(0.6)
        data, took = self.pending("?wait=10")
        self.assertEqual(data["pending"]["tool"], "phone_get_battery")
        self.assertGreater(took, 0.5)
        self.assertLess(took, 2.0, "the held request wakes when the call comes, not when the wait ends")
        server.PHONE_BRIDGE.post_result(data["pending"]["id"], "80%")
        t.join(5)
        self.assertEqual(out["result"], "80%")

    def test_a_call_already_waiting_is_answered_without_holding(self):
        self.pending()
        t, out = self.enqueue_later(0.0)
        time.sleep(0.2)
        data, took = self.pending("?wait=10")
        self.assertIsNotNone(data["pending"])
        self.assertLess(took, 0.5)
        server.PHONE_BRIDGE.post_result(data["pending"]["id"], "ok")
        t.join(5)

    def test_an_empty_wait_returns_after_it_and_keeps_the_heartbeat(self):
        data, took = self.pending("?wait=1")
        self.assertIsNone(data["pending"])
        self.assertGreater(took, 0.9)
        self.assertLess(took, 2.0)
        self.assertGreater(server.PHONE_BRIDGE.last_seen, time.time() - 0.5, "the heartbeat is renewed while it waits")
        self.assertTrue(server.PHONE_BRIDGE.get_status()["connected"])

    def test_the_wait_is_capped_and_bad_values_answer_at_once(self):
        with mock.patch.object(server, "PHONE_LONG_POLL_MAX_S", 0.5):
            _, took = self.pending("?wait=600")
        self.assertLess(took, 1.5)
        for bad in ("?wait=abc", "?wait=-5", "?wait=nan"):
            _, took = self.pending(bad)
            self.assertLess(took, 0.5, bad)

    def test_a_clipboard_change_ends_the_wait_and_is_carried(self):
        calls = {"n": 0}

        def klipper():
            calls["n"] += 1
            if calls["n"] < 3:
                return False
            with server.PHONE_BRIDGE.lock:
                server.PHONE_BRIDGE.clipboard = {"text": "from the PC", "hash": "h1", "source": "desktop", "updated_ms": 1}
            return True
        with mock.patch.object(server, "phone_clipboard_from_klipper", side_effect=klipper):
            data, took = self.pending("?wait=10")
        self.assertIsNone(data["pending"])
        self.assertEqual(data["clipboard"]["text"], "from the PC")
        self.assertLess(took, 3.0, "the wait ends at the change, not after 10 s")

    def test_the_wait_needs_the_key(self):
        req = urllib.request.Request(self.base + server.PHONE_PENDING_PATH + "?wait=5")
        t0 = time.monotonic()
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 401)
        self.assertLess(time.monotonic() - t0, 1.0)


if __name__ == "__main__":
    unittest.main()
