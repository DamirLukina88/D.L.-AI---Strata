#!/usr/bin/env python3
"""The empty-command guard (2026-12-06): on Qwen4 a refused `mcp` enable left Ray running `echo "loop257"` for 17
minutes and 190 rounds, and the edit-first watchdog's notes did not stop it.  Rounds of commands that only print get
a note at DL_NOOP_NOTE_AT and end the request at DL_NOOP_STOP_AT; a real call in between starts the count again."""
from __future__ import annotations

import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")   # the shared memory store stays out of these tests

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dl_cli as cli  # noqa: E402


def reply(content="", calls=None):
    return {"content": content, "reasoning": "", "tokens": 10, "prompt_tokens": 100,
            "finish_reason": "tool_calls" if calls else "stop", "tool_calls": calls or []}


def call(i, name, args):
    return [{"id": f"t{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]


class Rounds(unittest.TestCase):
    def test_what_counts_as_an_empty_command(self):
        echo = lambda c: call(1, "run_command", {"CommandLine": c})          # noqa: E731
        for c in ('echo "loop257"', "echo", "printf 'x\\n'", "true", ":", '  echo "Playwright already enabled — go"'):
            self.assertTrue(cli._noop_round(echo(c)), c)
        for c in ("echo x > out.txt", "echo x | tee f", "echo $(date)", "ls", "node test.js", "echo a && rm -rf b",
                  "python3 -m http.server 8765 &"):
            self.assertFalse(cli._noop_round(echo(c)), c)
        self.assertFalse(cli._noop_round([]))
        self.assertFalse(cli._noop_round(echo("echo hi") + call(2, "view_file", {"AbsolutePath": "/x"})))


class InTheLoop(unittest.TestCase):
    def run_loop(self, script, max_turns=40):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name)
        n = 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            return script(n, messages)

        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nexecute the plan"}]
        notes = []
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high", "effort_auto": False,
               "user_text": "execute the plan",
               "emit": lambda e: notes.append(e.get("text", "")) if e.get("type") == "notice" else None}
        env = {k: v for k, v in os.environ.items() if not k.startswith("DL_NOOP_")}
        env.update({"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0", "DL_EVIDENCE": "0",
                    "DL_ADVISOR": "0"})
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, env, clear=True):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=max_turns, session_context=ctx)
        return n, msgs, notes

    def test_echo_rounds_get_a_note_then_end_the_request(self):
        n, msgs, notes = self.run_loop(lambda i, m: reply("", call(i, "run_command", {"CommandLine": f'echo "loop{i}"'})))
        self.assertEqual(n, cli.NOOP_STOP_AT)                             # 8 rounds, not 40 (or for ever on yolo)
        told = [m for m in msgs if str(m.get("content", "")).startswith("[D.L. CLI] Your last")]
        self.assertEqual(len(told), 1)
        self.assertIn(f"last {cli.NOOP_NOTE_AT} commands", told[0]["content"])
        self.assertTrue(any(t.startswith("Stopped: 8 rounds in a row") for t in notes), notes)

    def test_a_real_call_starts_the_count_again(self):
        def script(i, m):
            if i > 14:
                return reply("Done.")
            if i % 5 == 0:
                return reply("", call(i, "list_dir", {"DirectoryPath": "."}))
            return reply("", call(i, "run_command", {"CommandLine": f'echo "step {i}"'}))
        n, msgs, notes = self.run_loop(script)
        self.assertEqual(n, 15)                                           # never 8 echo rounds in a row
        self.assertFalse(any(t.startswith("Stopped:") for t in notes))



WEATHER = {"type": "function", "function": {"name": "weather__get_weather", "description": "Weather.",
                                            "parameters": {"type": "object", "properties": {"day": {"type": "string"}}}}}
RUN = {"type": "function", "function": {"name": "run_command", "description": "Run.", "parameters": {"type": "object"}}}


class LateToolRescue(unittest.TestCase):
    """2026-12-08: Qwen4 answered `mcp enable weather` with `true` eight times (the tool was only in a <new_tools>
    note, DL_TOOLS_AT_END).  At the first empty round the shown, uncalled tools move into the header and a note names
    them, once a request."""

    def run_loop(self, script, late=True, called=False, env_extra=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name)
        n = 0
        heads = []

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            heads.append([t["function"]["name"] for t in messages[0].get(cli.TOOLS_HEAD, [])])
            return script(n, messages)

        system = {"role": "system", "content": "sys", cli.TOOLS_HEAD: [RUN],
                  cli.TOOLS_LATE: {"weather__get_weather": ["h", WEATHER]} if late else {}}
        msgs = [system, {"role": "user", "content": "[Now: x]\nweather tomorrow?"}]
        if called:
            msgs[1:1] = [{"role": "user", "content": "earlier"},
                         {"role": "assistant", "content": "", "tool_calls": call(0, "weather__get_weather", {})},
                         {"role": "tool", "tool_call_id": "t0", "content": "sunny"}]
        notes = []
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "low", "effort_auto": False,
               "user_text": "weather tomorrow?",
               "emit": lambda e: notes.append(e.get("text", "")) if e.get("type") == "notice" else None}
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DL_NOOP_", "DL_LATE_"))}
        env.update({"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0", "DL_EVIDENCE": "0",
                    "DL_ADVISOR": "0", **(env_extra or {})})
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.object(cli, "refresh_system", lambda *a, **k: None), \
             patch.dict(os.environ, env, clear=True):        # (a frozen system prompt keeps messages[0] in Ray)
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=20, session_context=ctx)
        return n, msgs, notes, heads

    @staticmethod
    def told(msgs):
        return [m for m in msgs if str(m.get("content", "")).startswith("[D.L. CLI] These tools are in your tool list")]

    def test_first_empty_round_moves_the_tool_into_the_header(self):
        def script(i, m):
            if i == 1:
                return reply("", call(i, "run_command", {"CommandLine": "true"}))
            if i == 2:
                return reply("", call(i, "weather__get_weather", {"day": "tomorrow"}))
            return reply("Sunny tomorrow.")
        n, msgs, notes, heads = self.run_loop(script)
        self.assertEqual(heads[0], ["run_command"])
        self.assertEqual(heads[1], ["run_command", "weather__get_weather"])      # declared at the start from now on
        self.assertEqual(msgs[0][cli.TOOLS_LATE], {})
        told = self.told(msgs)
        self.assertEqual(len(told), 1)
        self.assertIn("weather__get_weather", told[0]["content"])
        self.assertTrue(any("instead of weather__get_weather" in t for t in notes), notes)

    def test_once_a_request_and_the_stop_still_comes(self):
        n, msgs, notes, heads = self.run_loop(lambda i, m: reply("", call(i, "run_command", {"CommandLine": "true"})))
        self.assertEqual(n, cli.NOOP_STOP_AT)
        self.assertEqual(len(self.told(msgs)), 1)
        self.assertTrue(any(t.startswith("Stopped: 8 rounds") for t in notes), notes)

    def test_nothing_shown_or_already_called_or_off_changes_nothing(self):
        echo = lambda i, m: reply("", call(i, "run_command", {"CommandLine": "true"}))   # noqa: E731
        for kw in ({"late": False}, {"called": True}, {"env_extra": {"DL_LATE_TOOL_RESCUE": "0"}}):
            n, msgs, notes, heads = self.run_loop(echo, **kw)
            self.assertEqual(self.told(msgs), [], kw)
            self.assertTrue(all(h == ["run_command"] for h in heads), (kw, heads))

    def test_a_real_round_first_needs_no_rescue(self):
        def script(i, m):
            if i == 1:
                return reply("", call(i, "weather__get_weather", {"day": "tomorrow"}))
            return reply("Sunny.")
        n, msgs, notes, heads = self.run_loop(script)
        self.assertEqual(self.told(msgs), [])
        self.assertIn("weather__get_weather", msgs[0][cli.TOOLS_LATE])

if __name__ == "__main__":
    unittest.main(verbosity=2)
