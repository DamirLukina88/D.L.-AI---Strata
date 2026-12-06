"""The thinking budget's follow-up continues the engine's state (2026-12-06).

At the budget the server stops the engine and sends the prompt plus what was generated plus the wrap-up.  Qwen4's
engine (strata-q4-lite) reuses its state only when the next prompt extends every token it made, and it makes a few
more after the server's cut (an MTP window, a STOP seen a token late).  The follow-up left them out, so the engine read
the whole prompt again in the middle of the reply (29K tokens, 40 s on 2026-12-06).  The STOP drain now keeps them
(StrataEngine.overrun) and the server puts them in the reply before the wrap-up.

Run from the repo root: python -m pytest -q serve/test_wrap_up_overrun.py
"""
from __future__ import annotations

import io
import json
import queue
import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from serve import server  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402
from serve.server import REASONING_WRAP_UP, ByteTokenizer, Service, StrataEngine, serve  # noqa: E402
from serve.test_server import ThinkingEngine  # noqa: E402


class RunsOnEngine(ThinkingEngine):
    """ThinkingEngine with q4-lite's prompt reuse: it holds every token it made, the ones after the consumer stopped
    included, and reuses them only for a prompt that extends all of them.  `reused` per request, as on DONE."""
    RUN_ON = 3

    def __init__(self, tok):
        super().__init__(tok)
        self.held, self.reused_log, self.overrun = [], [], []

    def generate(self, ids, max_new, sampling, cancel, embeddings=None):
        self.overrun = []
        ok = len(self.held) > 0 and ids[:len(self.held)] == self.held and len(ids) > len(self.held)
        self.reused_log.append(len(self.held) if ok else 0)
        self.held = list(ids)
        inner = super().generate(ids, max_new, sampling, cancel, embeddings)
        made = []
        try:
            for t in inner:
                made.append(t)
                self.held.append(t)
                yield t
        finally:
            rest = list(inner)[:self.RUN_ON]          # what the engine made before it saw the STOP
            self.overrun = rest
            self.held.extend(rest)


class Overrun(unittest.TestCase):
    def setUp(self):
        self.tok = ByteTokenizer()
        self.engine = RunsOnEngine(self.tok)
        self.svc = Service(self.engine, self.tok, ChatTemplate(ROOT / "serve/chat_template.jinja"))
        self.httpd = serve(self.svc, port=0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def chat(self, **extra):
        body = {"model": "m", "messages": [{"role": "user", "content": "2+2?"}], "max_tokens": 400, **extra}
        req = urllib.request.Request(self.base + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    def test_the_follow_up_extends_every_token_the_engine_made(self):
        b = self.chat(reasoning_budget_tokens=20)
        first, second = self.engine.prompts
        thought = self.tok.encode(ThinkingEngine.THOUGHT[:20 + RunsOnEngine.RUN_ON])
        extra = self.tok.encode(REASONING_WRAP_UP, parse_special=True)
        self.assertEqual(second, first + thought + extra)
        self.assertEqual(self.engine.reused_log, [0, len(first) + len(thought)])   # the second pass reads only the wrap-up
        msg = b["choices"][0]["message"]
        wrap = REASONING_WRAP_UP.split("</think>")[0]
        self.assertEqual(msg["reasoning_content"], ThinkingEngine.THOUGHT[:20 + RunsOnEngine.RUN_ON] + wrap)
        self.assertEqual(msg["content"], ThinkingEngine.ANSWER)
        self.assertEqual(b["usage"]["completion_tokens"],
                         len(thought) + len(extra) + len(ThinkingEngine.ANSWER) + 1)

    def test_tokens_that_close_the_thinking_are_left_out(self):
        # past the cut the model wrote "</think>": not plain thinking, so the follow-up is the old one (re-read)
        self.engine.THOUGHT = "a" * 20 + "</think>\n\nNo."
        self.engine.RUN_ON = 5
        self.chat(reasoning_budget_tokens=20)
        first, second = self.engine.prompts
        self.assertEqual(second, first + self.tok.encode("a" * 20)
                         + self.tok.encode(REASONING_WRAP_UP, parse_special=True))


class FakeProc:
    def __init__(self):
        self.stdin = io.StringIO()

    def poll(self):
        return None


class DrainKeepsTokens(unittest.TestCase):
    def test_tokens_after_the_stop_are_kept(self):
        e = StrataEngine.__new__(StrataEngine)
        e.alive = lambda: True
        e.batch, e.multi, e.silence_s, e.can_stop = 0, 0, 0, True
        e.lines = queue.Queue()
        e.proc = FakeProc()
        e.sampling_keys = lambda sampling: ""
        e.exit_code = lambda: 1
        for line in ("T 7", "T 8", "T 9", "DONE 3 3 1.0 2.0 cancel 0 0 0 0 0"):
            e.lines.put(line)
        with mock.patch.object(server.bias_api, "validate_request", lambda *a, **k: None), \
                mock.patch.object(server, "ENGINE_STALL_S", 0):
            gen = e.generate([1, 2, 3], 8, {}, threading.Event())
            self.assertEqual(next(gen), 7)
            gen.close()
        self.assertIn("STOP", e.proc.stdin.getvalue())
        self.assertEqual(e.overrun, [8, 9])
        self.assertEqual(e.last["finish"], "cancel")


if __name__ == "__main__":
    unittest.main()
