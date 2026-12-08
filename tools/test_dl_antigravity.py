"""tools/test_dl_antigravity.py - the Antigravity built-in (tools/dl_antigravity.py) against a fake `agy` program: the
command line (no-tools agent, sandbox, no slash commands, an empty folder), the two models, the answer and its errors,
the agent file, a stop by the user, and the registration.  No network, no Google account.

    python tools/test_dl_antigravity.py
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dl_mcp  # noqa: E402
import dl_antigravity as ag  # noqa: E402

# Logs its arguments and folder, then answers like agy 2.38 does with --output-format json.
FAKE = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys, time
    args = sys.argv[1:]
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"args": args, "cwd": os.getcwd(), "files": os.listdir(".")}) + "\\n")
    mode = os.environ.get("FAKE_MODE", "")
    if mode == "sleep":
        time.sleep(30)
    if mode == "error":
        print(json.dumps({"conversation_id": "", "status": "ERROR", "response": "",
                          "error": "invalid model selection\\nAvailable models: ..."}))
        sys.exit(1)
    if mode == "signin":
        print("error: not signed in; run agy to sign in", file=sys.stderr); sys.exit(1)
    if mode == "garbage":
        print("Segmentation fault", file=sys.stderr); sys.exit(139)
    model = args[args.index("--model") + 1]
    print(json.dumps({"conversation_id": "c1", "status": "SUCCESS", "response": f"advice from {model}\\n",
                      "duration_seconds": 12.4, "num_turns": 1, "usage": {"input_tokens": 6500}}))
    """)


class AgyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cli = root / "agy"
        self.cli.write_text(FAKE)
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IXUSR)
        self.log = root / "log.jsonl"
        self.agents = root / "agents"
        self.env = mock.patch.dict(os.environ, {"DL_AGY_BIN": str(self.cli), "FAKE_LOG": str(self.log),
                                                "DL_AGY_AGENTS_DIR": str(self.agents)})
        self.env.start()
        for k in ("DL_AGY_EASY_MODEL", "DL_AGY_HARD_MODEL", "DL_AGY_TIMEOUT", "FAKE_MODE"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def calls(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_easy_runs_hydrogen_with_the_no_tools_agent_in_an_empty_folder(self):
        out = ag.call("ask_easy", {"prompt": "why does mulberry32 go negative?"})
        self.assertEqual(out, "[model: gemini-4-hydrogen-low; 12 s]\n\nadvice from gemini-4-hydrogen-low")
        c = self.calls()[-1]
        self.assertEqual(c["args"], ["-p", "why does mulberry32 go negative?", "--agent", "ray-helper", "--model",
                                     "gemini-4-hydrogen-low", "--output-format", "json", "--print-timeout", "300s",
                                     "--sandbox", "--disable-slash-commands"])
        self.assertEqual(c["files"], [])
        self.assertIn("dl-agy-", c["cwd"])
        self.assertFalse(Path(c["cwd"]).exists(), "the folder is removed afterwards")

    def test_hard_runs_neon_and_models_and_timeout_come_from_settings(self):
        self.assertIn("[model: gemini-4-neon-high;", ag.call("ask_hard", {"prompt": "x"}))
        with mock.patch.dict(os.environ, {"DL_AGY_HARD_MODEL": "gemini-4-neon-xhigh", "DL_AGY_TIMEOUT": "90"}):
            ag.call("ask_hard", {"prompt": "x"})
        args = self.calls()[-1]["args"]
        self.assertEqual(args[args.index("--model") + 1], "gemini-4-neon-xhigh")
        self.assertEqual(args[args.index("--print-timeout") + 1], "90s")

    def test_instructions_go_before_the_question(self):
        ag.call("ask_easy", {"prompt": "the code", "instructions": "at most 5 lines"})
        self.assertEqual(self.calls()[-1]["args"][1], "## How to answer\nat most 5 lines\n\n## The question\nthe code")

    def test_the_agent_file_is_written_when_missing_and_refused_when_it_allows_tools(self):
        ag.call("ask_easy", {"prompt": "x"})
        text = (self.agents / "ray-helper.md").read_text()
        self.assertIn("tools: []", text)
        (self.agents / "ray-helper.md").write_text(text.replace("tools: []", "tools: [read_file]"))
        n = len(self.calls())
        out = ag.call("ask_easy", {"prompt": "x"})
        self.assertTrue(out.startswith("Error:") and "tools: []" in out, out)
        self.assertEqual(len(self.calls()), n, "nothing is sent with an agent that has tools")

    def test_errors_are_text_starting_with_error(self):
        for mode, want in (("error", "Error: the Antigravity CLI failed: invalid model selection"),
                           ("signin", "Error: the Antigravity CLI is not signed in"),
                           ("garbage", "Error: the Antigravity CLI failed: Segmentation fault")):
            with mock.patch.dict(os.environ, {"FAKE_MODE": mode}):
                out = ag.call("ask_easy", {"prompt": "x"})
            self.assertTrue(out.startswith(want), (mode, out))
        self.assertIn("empty", ag.call("ask_easy", {"prompt": "  "}))
        with mock.patch.dict(os.environ, {"DL_AGY_BIN": str(self.cli.parent / "nope")}):
            self.assertIn("not installed", ag.call("ask_easy", {"prompt": "x"}))

    def test_a_long_question_is_cut_to_fit_one_argument(self):
        ag.call("ask_easy", {"prompt": "é" * 100_000})
        sent = self.calls()[-1]["args"][1]
        self.assertLessEqual(len(sent.encode()), ag.MAX_PROMPT_BYTES)
        self.assertTrue(sent.endswith("[... cut: the question was too long]"))

    def test_a_stop_kills_the_call(self):
        stop = threading.Event()
        threading.Timer(1.0, stop.set).start()
        t0 = time.monotonic()
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            dl_mcp.CALL.cancel = stop
            try:
                out = ag.call("ask_hard", {"prompt": "x"})
            finally:
                dl_mcp.CALL.cancel = None
        self.assertEqual(out, "Error: stopped by the user.")
        self.assertLess(time.monotonic() - t0, 10)

    def test_the_builtin_server_hands_the_stop_to_the_tool(self):
        seen = {}
        dl_mcp.register_builtin("probe", [], lambda tool, args: seen.setdefault("c", dl_mcp.CALL.cancel) and "ok")
        ev = threading.Event()
        dl_mcp.BuiltinServer("probe").call("t", {}, 0, ev)
        self.assertIs(seen["c"], ev)
        self.assertIsNone(dl_mcp.CALL.cancel)
        del dl_mcp.BUILTINS["probe"]

    def test_registered_as_a_builtin(self):
        import dl_tools_impl  # noqa: F401  (registers the built-ins)
        tools, handler = dl_mcp.BUILTINS["antigravity"]
        self.assertEqual((handler.__name__, Path(handler.__code__.co_filename).resolve()),
                         ("call", Path(ag.__file__).resolve()))
        self.assertEqual([t["name"] for t in tools], ["ask_easy", "ask_hard"])


if __name__ == "__main__":
    unittest.main()
