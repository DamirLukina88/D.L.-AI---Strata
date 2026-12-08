#!/usr/bin/env python3
"""The tool-choice bench's pass rule (2026-12-08): a server case passes when a wanted server's tool was called with no
placeholder command (`true`, `echo ...`) before it.  Turned on alone passed until then, so Qwen4's weather case that ran
`true` eight times after `mcp enable weather` counted as a pass in four runs."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ray_toolchoice_bench as rtc  # noqa: E402

W1 = next(c for c in rtc.CASES if c["id"] == "W1")
W12 = next(c for c in rtc.CASES if c["id"] == "W12")
N1 = next(c for c in rtc.CASES if c["id"] == "N1")
ENABLE = {"name": "mcp", "args": {"action": "enable", "server": "weather"}}
WEATHER = {"name": "weather__get_weather", "args": {"day": "tomorrow"}}


def rec(*calls, reply="Sunny.", enabled=("weather",)):
    return {"enabled": [{"server": s, "why": "asked by the model"} for s in enabled], "tool_calls": list(calls),
            "notices": [], "reply": reply}


def cmd(line):
    return {"name": "run_command", "args": {"CommandLine": line}}


class PassRule(unittest.TestCase):
    def test_turned_on_and_called(self):
        self.assertTrue(rtc.passed(W1, rec(ENABLE, WEATHER)))

    def test_turned_on_only_fails_now_and_passed_before(self):
        r = rec(ENABLE, *[cmd("true")] * 8)
        self.assertTrue(rtc.reached(W1, r))
        self.assertFalse(rtc.passed(W1, r))
        self.assertEqual(rtc.placeholders_before_use(W1, r), 8)

    def test_placeholder_before_the_tool_fails(self):
        r = rec(ENABLE, cmd('echo "placeholder"'), WEATHER)
        self.assertTrue(rtc.called(W1, r))
        self.assertFalse(rtc.passed(W1, r))
        self.assertEqual(rtc.placeholders_before_use(W1, r), 1)

    def test_a_real_command_is_no_placeholder(self):
        r = rec(ENABLE, cmd("curl -s wttr.in/Zagreb > w.txt"), WEATHER)
        self.assertTrue(rtc.passed(W1, r))

    def test_built_in_wanted_tool(self):
        self.assertTrue(rtc.passed(W12, rec({"name": "get_system_health", "args": {}}, enabled=())))
        self.assertTrue(rtc.passed(W12, rec(cmd("rocm-smi --showmeminfo vram"), enabled=())))
        self.assertFalse(rtc.passed(W12, rec(cmd("true"), enabled=())))      # a placeholder is not the wanted command

    def test_no_server_case_unchanged(self):
        self.assertTrue(rtc.passed(N1, rec(reply="391", enabled=())))
        self.assertFalse(rtc.passed(N1, rec(ENABLE, reply="391")))

    def test_report_counts_both_rules(self):
        res = {"label": "t", "started": "now", "repeat": 1, "results": [
            {"id": "W1", "n": 1, "ok": False, "rec": {**rec(ENABLE, cmd("true")), "first_text_s": 1.0, "seconds": 2.0,
                                                      "notices": ["Stopped: 8 rounds in a row ran only commands that "
                                                                  "print text and do nothing (echo ...)."]}}]}
        head = rtc.report(res).split("| Case |")[0]
        self.assertIn("0/1 runs called a right one's tool", head)
        self.assertIn("1/1 reached for one", head)
        self.assertIn("1 ran placeholder commands", head)
        self.assertIn("placeholder watchdog 1", head)


if __name__ == "__main__":
    unittest.main(verbosity=2)
