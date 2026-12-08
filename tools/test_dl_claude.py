"""tools/test_dl_claude.py - the Claude built-in (tools/dl_claude.py) against a fake `claude` program: the command line
(every tool off, no MCP, no user settings, no saved session, an empty folder, the question on stdin), the two models,
the answer and its errors, a stop by the user, and the registration.  No network, no Anthropic account.

    python tools/test_dl_claude.py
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
import dl_claude as cl  # noqa: E402

# Logs its arguments, folder and stdin, then answers like Claude Code 2.1 does with --output-format json.
FAKE = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys, time
    args = sys.argv[1:]
    stdin = sys.stdin.read()
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"args": args, "cwd": os.getcwd(), "files": os.listdir("."), "stdin": stdin}) + "\\n")
    mode = os.environ.get("FAKE_MODE", "")
    if mode == "sleep":
        time.sleep(30)
    if mode == "signin":
        print(json.dumps({"is_error": True, "result": "Not logged in \\u00b7 Please run /login",
                          "terminal_reason": "api_error"})); sys.exit(1)
    if mode == "model":
        print(json.dumps({"is_error": True, "result": "There's an issue with the selected model (x).",
                          "terminal_reason": "api_error"})); sys.exit(1)
    if mode == "garbage":
        print("Segmentation fault", file=sys.stderr); sys.exit(139)
    model = args[args.index("--model") + 1]
    print(json.dumps({"is_error": False, "result": f"Error handling aside, advice from {model}\\n",
                      "duration_ms": 3200, "num_turns": 1, "terminal_reason": "completed"}))
    """)


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cli = root / "claude"
        self.cli.write_text(FAKE)
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IXUSR)
        self.log = root / "log.jsonl"
        self.env = mock.patch.dict(os.environ, {"DL_CLAUDE_BIN": str(self.cli), "FAKE_LOG": str(self.log)})
        self.env.start()
        for k in ("DL_CLAUDE_EASY_MODEL", "DL_CLAUDE_HARD_MODEL", "DL_CLAUDE_EASY_EFFORT", "DL_CLAUDE_HARD_EFFORT",
                  "DL_CLAUDE_TIMEOUT", "FAKE_MODE"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def calls(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_easy_runs_sonnet_with_every_tool_off_in_an_empty_folder(self):
        out = cl.call("ask_easy", {"prompt": "why does mulberry32 go negative?"})
        self.assertEqual(out, "[model: claude-sonnet-5-5 low; 3 s]\n\nError handling aside, advice from "
                              "claude-sonnet-5-5")
        c = self.calls()[-1]
        self.assertEqual(c["args"][:-2], ["-p", "--model", "claude-sonnet-5-5", "--effort", "low", "--tools", "",
                                          "--strict-mcp-config", "--setting-sources", "project",
                                          "--no-session-persistence", "--output-format", "json"])
        self.assertEqual(c["args"][-2:], ["--system-prompt", cl.BASE])
        self.assertEqual(c["stdin"], "why does mulberry32 go negative?")
        self.assertEqual(c["files"], [])
        self.assertIn("dl-claude-", c["cwd"])
        self.assertFalse(Path(c["cwd"]).exists(), "the folder is removed afterwards")

    def test_hard_runs_opus_high_and_settings_change_them(self):
        self.assertIn("[model: claude-opus-5-5 high;", cl.call("ask_hard", {"prompt": "x"}))
        with mock.patch.dict(os.environ, {"DL_CLAUDE_HARD_MODEL": "claude-opus-5-5", "DL_CLAUDE_HARD_EFFORT": "max"}):
            cl.call("ask_hard", {"prompt": "x"})
        args = self.calls()[-1]["args"]
        self.assertEqual(args[args.index("--effort") + 1], "max")

    def test_instructions_go_into_the_system_prompt(self):
        cl.call("ask_easy", {"prompt": "the code", "instructions": "at most 5 lines"})
        c = self.calls()[-1]
        self.assertEqual(c["args"][-1], cl.BASE + "\n\nHow to answer:\nat most 5 lines")
        self.assertEqual(c["stdin"], "the code")

    def test_a_long_question_goes_whole_on_stdin(self):
        cl.call("ask_easy", {"prompt": "é" * 200_000})
        self.assertEqual(len(self.calls()[-1]["stdin"]), 200_000)

    def test_errors_are_text_starting_with_error(self):
        for mode, want in (("signin", "Error: the Claude Code CLI is not signed in"),
                           ("model", "Error: the Claude Code CLI failed: There's an issue with the selected model"),
                           ("garbage", "Error: the Claude Code CLI failed: Segmentation fault")):
            with mock.patch.dict(os.environ, {"FAKE_MODE": mode}):
                out = cl.call("ask_easy", {"prompt": "x"})
            self.assertTrue(out.startswith(want), (mode, out))
        self.assertIn("claude setup-token", cl.NOT_SIGNED_IN)
        self.assertIn("empty", cl.call("ask_easy", {"prompt": "  "}))
        with mock.patch.dict(os.environ, {"DL_CLAUDE_BIN": str(self.cli.parent / "nope")}):
            self.assertIn("not installed", cl.call("ask_easy", {"prompt": "x"}))

    def test_a_stop_kills_the_call(self):
        stop = threading.Event()
        threading.Timer(1.0, stop.set).start()
        t0 = time.monotonic()
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            dl_mcp.CALL.cancel = stop
            try:
                out = cl.call("ask_hard", {"prompt": "x"})
            finally:
                dl_mcp.CALL.cancel = None
        self.assertEqual(out, "Error: stopped by the user.")
        self.assertLess(time.monotonic() - t0, 10)

    def test_registered_as_a_builtin(self):
        import dl_tools_impl  # noqa: F401  (registers the built-ins)
        tools, handler = dl_mcp.BUILTINS["claude"]
        self.assertEqual((handler.__name__, Path(handler.__code__.co_filename).resolve()),
                         ("call", Path(cl.__file__).resolve()))
        self.assertEqual([t["name"] for t in tools], ["ask_easy", "ask_hard"])


if __name__ == "__main__":
    unittest.main()
