"""/v1/ray/chat (the Ray Android app's voice drawer) over a fake session daemon: the answer arrives as content, the
model's thinking as reasoning_content and a tool call as ray_tool, so the drawer can show each.

Run from the repo root: python -m unittest serve.test_ray_chat
"""
import json
import socket
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serve.server as server  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402
from serve.server import ByteTokenizer, MockEngine, Service, serve  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

# what dl_sessiond sends for one turn, in order
TURN = [
    {"type": "user", "text": "hi"},
    {"type": "thinking", "text": "The user says hi. "},
    {"type": "thinking", "text": "Check the battery first."},
    {"type": "text", "text": "Checking now."},
    {"type": "tool_call", "id": "c1", "name": "phone__phone_get_battery", "args": {}},
    {"type": "tool_result", "id": "c1", "text": "80%"},
    {"type": "text", "text": "Hi! "},
    {"type": "text", "text": "Your battery is at 80%."},
    {"type": "turn_end"},
]


class FakeSessiond:
    """A Unix socket that answers attach with hello and an input with TURN, recording what it was sent."""

    def __init__(self, path: Path):
        self.path = path
        self.received = []
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(path))
        self.sock.listen(4)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        with conn, conn.makefile("rb") as f:
            for line in f:
                op = json.loads(line)
                self.received.append(op)
                if op.get("op") == "attach":
                    conn.sendall(b'{"type": "hello"}\n')
                elif op.get("op") == "input" and op.get("text") != "silent":   # "silent": a turn that says nothing
                    for ev in TURN:
                        conn.sendall((json.dumps(ev) + "\n").encode())

    def close(self):
        self.sock.close()


class RayChatStream(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sessiond = FakeSessiond(Path(cls.tmp.name) / "sessiond.sock")
        cls.patch = mock.patch.object(server, "SESSIOND_SOCKET", cls.sessiond.path)
        cls.patch.start()
        tok = ByteTokenizer()
        cls.httpd = serve(Service(MockEngine(tok, "ok", max_context=4096), tok,
                                  ChatTemplate(ROOT / "serve/chat_template.jinja")), port=0)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.patch.stop()
        cls.sessiond.close()
        cls.tmp.cleanup()

    def chunks(self, body):
        req = urllib.request.Request(self.base + "/v1/ray/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
        out = []
        with urllib.request.urlopen(req, timeout=30) as r:
            for raw in r:
                line = raw.decode().strip()
                if not line.startswith("data: "):
                    continue
                data = line[len("data: "):]
                if data == "[DONE]":
                    out.append("[DONE]")
                    break
                out.append(json.loads(data))
        return out

    def test_answer_thinking_and_tool_calls_are_told_apart(self):
        out = self.chunks({"messages": [{"role": "user", "content": "hi"}], "stream": True, "voice": True})
        self.assertEqual(out[-1], "[DONE]")
        deltas = [c["choices"][0]["delta"] for c in out[:-1]]
        # the preamble before the tool and the answer after it are spaced apart
        self.assertEqual("".join(d.get("content", "") for d in deltas), "Checking now. Hi! Your battery is at 80%.")
        self.assertEqual("".join(d.get("reasoning_content", "") for d in deltas),
                         "The user says hi. Check the battery first.")
        self.assertEqual([c["ray_tool"]["name"] for c in out[:-1] if "ray_tool" in c], ["phone__phone_get_battery"])
        # the order holds: thinking, then the tool, then the answer
        kinds = ["think" if "reasoning_content" in d else "tool" if "ray_tool" in c else "text"
                 for c, d in zip(out[:-1], deltas)]
        self.assertEqual(kinds, ["think", "think", "text", "tool", "text", "text"])
        # the prompt reached the session as a spoken one from the Android app
        sent = [op for op in self.sessiond.received if op.get("op") == "input"][-1]
        self.assertEqual((sent["text"], sent["voice"], sent["origin"]), ("hi", True, "ray-android"))


    def test_non_streaming_reply_is_spaced_too(self):
        req = urllib.request.Request(self.base + "/v1/ray/chat", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"messages": [{"role": "user", "content": "hi"}],
                                                      "stream": False}).encode())
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.loads(r.read())
        self.assertEqual(body["choices"][0]["message"]["content"], "Checking now. Hi! Your battery is at 80%.")

    def test_a_foreign_page_cannot_drive_the_session(self):
        # /api/code/session's input wants Strata's own page; /v1/ray/chat sends the same op to the daemon
        before = len([op for op in self.sessiond.received if op.get("op") == "input"])
        for origin in ("http://localhost:3000", "chrome-extension://abc", "https://evil.example"):
            with self.subTest(origin=origin):
                req = urllib.request.Request(self.base + "/v1/ray/chat", headers={"Content-Type": "application/json",
                                                                                  "Origin": origin},
                                             data=json.dumps({"messages": [{"role": "user", "content": "run ls"}],
                                                              "stream": False}).encode())
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(req, timeout=30)
                caught.exception.close()
                self.assertEqual(caught.exception.code, 403)
        self.assertEqual(len([op for op in self.sessiond.received if op.get("op") == "input"]), before)

    def test_a_silent_session_gets_an_answer_not_a_dropped_request(self):
        # the socket's limit ended the request with no HTTP answer at all (non-streamed) or without [DONE]
        with mock.patch.object(server, "RAY_CHAT_SILENCE_S", 0.3):
            req = urllib.request.Request(self.base + "/v1/ray/chat", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"messages": [{"role": "user", "content": "silent"}],
                                                          "stream": False}).encode())
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req, timeout=30)
            caught.exception.close()
            self.assertEqual(caught.exception.code, 504)
            out = self.chunks({"messages": [{"role": "user", "content": "silent"}], "stream": True})
        self.assertEqual(out[-1], "[DONE]")
        self.assertIn("sent nothing", out[0]["error"]["message"])


class RayChatPersona(unittest.TestCase):
    """Without the session daemon /v1/ray/chat answers with Ray's persona, which names the model this server runs
    (2026-12-05: it named the coder while Qwen4 ran)."""

    def test_the_persona_names_the_running_model(self):
        tok = ByteTokenizer()
        svc = Service(MockEngine(tok, "ok", max_context=4096), tok, ChatTemplate(ROOT / "serve/chat_template.jinja"))
        svc.model = "qwen4-35b-a3b-compact"
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "qwen4-35b-a3b-compact.json").write_text(json.dumps(
                {"settings": {"DL_MODEL_NAME": "Qwen4-35B-A3B Compact"}}))
            env = {"DL_MODEL_PROFILES": d}
            seen = []
            real = svc.render_prompt

            def render(messages, tools, kwargs):
                seen.append(messages)
                return real(messages, tools, kwargs)
            with mock.patch.dict("os.environ", env), mock.patch.object(server, "SESSIOND_SOCKET", Path(d) / "none.sock"), \
                    mock.patch.object(svc, "render_prompt", render):
                import os
                os.environ.pop("DL_MODEL_NAME", None)
                httpd = serve(svc, port=0)
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{httpd.server_address[1]}/v1/ray/chat",
                        data=json.dumps({"messages": [{"role": "user", "content": "who are you"}], "stream": False}).encode(),
                        headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=30).read()
                finally:
                    httpd.shutdown()
                    httpd.server_close()
        system = next(m["content"] for m in seen[0] if m.get("role") == "system")
        self.assertIn("The model underneath is Qwen4-35B-A3B Compact (", system)
        self.assertNotIn("Qwen3.8-Flash-Next Coder", system)


if __name__ == "__main__":
    unittest.main()
