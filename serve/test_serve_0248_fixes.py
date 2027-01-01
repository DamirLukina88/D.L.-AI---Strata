"""Upstream fixes of v0.2.47 and v0.2.48 in this fork's server: shortened tool names (#11406), progress of another request
(#12108), and the engine's own words when it does not start."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from serve import api_formats, frontend, server

ROOT = Path(__file__).resolve().parents[1]


def call(written: str, *names: str) -> list:
    """The calls read from a reply that names the tool `written`, with these tools declared."""
    tools = [{"name": n, "parameters": {"type": "object", "properties": {"command": {"type": "string"}}}} for n in names]
    p = frontend.OutputParser(thinking=False, tools=tools, recover=True, declared_only=True)
    text = f"<tool_call>\n<function={written}>\n<parameter=command>\nls\n</parameter>\n</function>\n</tool_call>"
    return [(e.call.name, e.call.arguments) for e in p.feed(text) + p.finish("stop") if e.kind == "tool_call"]


class ShortenedNames(unittest.TestCase):
    def test_a_name_that_fits_one_tool_only(self):
        ls = {"command": "ls"}
        self.assertEqual(call("run", "run_command", "read_file"), [("run_command", ls)])
        self.assertEqual(call("run_command=command", "run_command", "read_file"), [("run_command", ls)])
        self.assertEqual(call("read", "read_file", "read_folder"), [])                 # which one?
        self.assertEqual(call("read", "read", "read_file"), [("read", ls)])            # a declared name wins
        self.assertEqual(call("delete=x", "run_command"), [])


class Progress(unittest.TestCase):
    def test_a_waiting_request_does_not_show_another_ones_progress(self):
        tok = server.ByteTokenizer()
        svc = server.Service(server.MockEngine(tok, "hi", max_context=4096), tok,
                             frontend.ChatTemplate(ROOT / "serve/chat_template.jinja"))
        reading = {"total": 20007, "cache": 0, "processed": 20007, "time_ms": 500}
        run = [("ping", "queued"), ("ping", None), ("event", frontend.Event("content", "ok")),
               ("done", {"finish": "stop", "prompt_tokens": 5, "completion_tokens": 1})]
        with mock.patch.object(api_formats, "prompt_progress", return_value=reading):
            chunks = list(server.openai_chunks(svc, {"return_progress": True}, [1, 2], False, None, 10,
                                               threading.Event(), run=run))
        self.assertIsNone(chunks[0])
        self.assertEqual([c["prompt_progress"] for c in chunks if c and "prompt_progress" in c], [reading])


class StartError(unittest.TestCase):
    def test_the_engine_s_own_words_are_in_the_error(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        engine = Path(tmp.name, "engine")
        engine.write_text("#!/bin/sh\necho INFO engine=x\necho ERR the drafter has no word list\nexit 1\n")
        engine.chmod(0o755)
        with mock.patch.object(server, "START_RETRIES", 0), self.assertRaises(server.EngineDied) as e:
            server.StrataEngine(str(engine), [], tmp.name, None)
        self.assertIn("the drafter has no word list", str(e.exception))


if __name__ == "__main__":
    unittest.main()
