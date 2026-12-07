"""pc_music_mcp: songs, the Liked songs and links open in Ray's Brave profile; pause/next/previous go to its player;
and every prompt says where it was typed (phone, PC, another computer), so music plays there.  No Brave, no network.

Run from the repo root: python tools/test_pc_music.py
"""
import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")   # the shared memory store stays out of these tests

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dl_cli  # noqa: E402
import pc_music_mcp as pc  # noqa: E402

SONG = {"video_id": "BSTsnWoslP4", "title": "Bohemian Rhapsody", "artist": "Queen"}


class PlayOnThePc(unittest.TestCase):
    def play(self, args):
        with mock.patch.object(pc, "find_song", return_value=SONG), \
                mock.patch.object(pc, "open_one_tab", return_value=None) as tab, \
                mock.patch.object(pc, "make_it_play", return_value=True):
            return pc.play_music(args), tab

    def test_a_song(self):
        res, tab = self.play({"query": "bohemian rhapsody"})
        tab.assert_called_once_with("https://music.youtube.com/watch?v=BSTsnWoslP4")
        self.assertTrue(res.startswith("Playing 'Bohemian Rhapsody' by Queen on the PC."))

    def test_no_query_plays_the_liked_songs(self):
        res, tab = self.play({})
        tab.assert_called_once_with(pc.LIKED_PAGE)

    def test_only_youtube_links(self):
        res, tab = self.play({"url": "https://evil.example/x"})
        tab.assert_not_called()
        self.assertTrue(res.startswith("Error"))

    def test_the_answer_is_short(self):
        self.assertTrue(self.play({"query": "x"})[0].endswith(pc.SHORT_ANSWER))


class Controls(unittest.TestCase):
    def test_actions_go_to_the_player(self):
        with mock.patch.object(pc, "target_player", return_value="org.mpris.MediaPlayer2.brave.instance7"), \
                mock.patch.object(pc, "_gdbus", return_value="()") as bus:
            self.assertTrue(pc.control_media({"action": "next"}).startswith("Skipped"))
        self.assertIn("org.mpris.MediaPlayer2.Player.Next", bus.call_args[0][0])

    def test_nothing_to_control(self):
        with mock.patch.object(pc, "target_player", return_value=None):
            self.assertIn("pc_play_music", pc.control_media({"action": "play"}))

    def test_a_notification_gets_no_answer(self):
        self.assertIsNone(pc.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = {t["name"] for t in pc.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
        self.assertEqual(names, {"pc_play_music", "pc_control_media", "pc_get_now_playing"})


class WhereThePromptCameFrom(unittest.TestCase):
    def test_the_ray_app_is_the_phone(self):
        self.assertEqual(dl_cli.device_of("ray-android"), "phone")
        self.assertEqual(dl_cli.device_of("ray-android-app-abc"), "phone")
        self.assertEqual(dl_cli.device_of("web-123"), "pc")

    def test_the_now_line_says_it(self):
        self.assertIn("sent from: the phone", dl_cli.now_line("phone"))
        self.assertIn("sent from: the PC", dl_cli.now_line("pc"))
        self.assertIn("ask: the phone or the PC?", dl_cli.now_line("remote"))
        self.assertNotIn("sent from", dl_cli.now_line())
        self.assertRegex(dl_cli.with_now("hi", "phone"), dl_cli.NOW_PREFIX)



class PageEvalWithoutPackages(unittest.TestCase):
    """2026-12-07: page_eval needed the `websockets` package, absent here, so the Liked songs never started.  The
    standard-library client against a fake DevTools tab: handshake, a masked frame in, an event, then the answer
    (126-length frame) out."""

    def test_round_trip(self):
        import base64, hashlib, json as _json, socket, struct, threading
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        got = {}

        def frame(obj):
            data = _json.dumps(obj).encode()
            n = len(data)
            return bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n)) + data

        def serve():
            c, _ = srv.accept()
            head = b""
            while b"\r\n\r\n" not in head:
                head += c.recv(4096)
            key = [l.split(b": ", 1)[1] for l in head.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
            acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
            b0, b1 = c.recv(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", c.recv(2))[0]
            mask = c.recv(4)
            body = b""
            while len(body) < n:
                body += c.recv(n - len(body))
            got["msg"] = _json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(body)))
            c.sendall(frame({"method": "Runtime.consoleAPICalled", "params": {}}) +
                      frame({"id": 1, "result": {"result": {"type": "boolean", "value": True, "pad": "x" * 300}}}))
            c.close()

        threading.Thread(target=serve, daemon=True).start()
        msg = pc._ws_eval(f"ws://127.0.0.1:{port}/devtools/page/ABC",
                          {"id": 1, "method": "Runtime.evaluate", "params": {"expression": "1", "returnByValue": True}})
        srv.close()
        self.assertEqual(got["msg"]["method"], "Runtime.evaluate")
        self.assertIs(msg["result"]["result"]["value"], True)

class RestoredTabsClose(unittest.TestCase):
    """2026-12-07: the music window had ended without a clean exit; the next start of Brave brought back its Liked-songs
    tab next to the new one, and both played.  After a start only the new tab stays."""

    def fake(self, pages):
        closed = []

        def cdp(path, method="GET", timeout=3.0):
            if path == "/json/list":
                return [p for p in pages if p["id"] not in closed]
            if path.startswith("/json/close/"):
                closed.append(path.rsplit("/", 1)[1])
                return "Target is closing"
            raise AssertionError(path)
        return cdp, closed

    def test_a_start_keeps_only_the_new_tab(self):
        cdp, closed = self.fake([{"id": "B", "type": "page", "url": "https://music.youtube.com/watch?v=old&list=LM"},
                                 {"id": "A", "type": "page", "url": pc.LIKED_PAGE},
                                 {"id": "W", "type": "service_worker", "url": "https://music.youtube.com/sw.js"}])
        with mock.patch.object(pc, "running", return_value=False), \
                mock.patch.object(pc, "launch", return_value=None), mock.patch.object(pc, "_cdp", side_effect=cdp):
            self.assertIsNone(pc.open_one_tab(pc.LIKED_PAGE))
        self.assertEqual(closed, ["B"])

    def test_no_match_keeps_the_newest_page(self):
        cdp, closed = self.fake([{"id": "N", "type": "page", "url": "https://music.youtube.com/"},
                                 {"id": "O", "type": "page", "url": "about:blank"}])
        with mock.patch.object(pc, "_cdp", side_effect=cdp):
            pc.close_other_tabs(pc.LIKED_PAGE, wait_s=0)
        self.assertEqual(closed, ["O"])


    def test_after_play_only_the_pressed_page_stays(self):
        cdp, closed = self.fake([{"id": "P", "type": "page", "url": "https://music.youtube.com/watch?v=a&list=LM"},
                                 {"id": "Q", "type": "page", "url": "https://music.youtube.com/watch?v=b&list=LM"}])
        with mock.patch.object(pc, "open_one_tab", return_value=None), \
                mock.patch.object(pc, "make_it_play", return_value=True), mock.patch.object(pc, "_cdp", side_effect=cdp):
            self.assertTrue(pc.play_music({}).startswith("Playing the Liked songs on the PC."))
        self.assertEqual(closed, ["Q"])

if __name__ == "__main__":
    unittest.main()
