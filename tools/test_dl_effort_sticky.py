"""tools/test_dl_effort_sticky.py - a model whose profile sets DL_EFFORT_STICKY / DL_MCP_IDLE_TURNS (Qwen4-35B-A3B).

Qwen4's template writes the thinking level as the prompt's first sentence and its tool list right after, and its engine
keeps a prompt only while the next one extends it.  On 2026-12-06, 6 of 11 requests read the whole conversation again
(20-31K tokens, 30-45 s each) because Ray lowered the level or turned an MCP server off between turns.  With the two
settings the level a conversation sends never goes down (a lower pick becomes a budget) and unused servers stay on.
No model, no network.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_effort_sticky.py
"""
from __future__ import annotations

import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dl_cli  # noqa: E402
import dl_effort  # noqa: E402
import dl_mcp  # noqa: E402
import dl_profile  # noqa: E402
from test_dl_mcp import registry  # noqa: E402


class StickyEffort(unittest.TestCase):
    def test_the_first_request_sends_its_own_level_and_marks_it(self):
        msgs = [{"role": "user", "content": "hi"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, "low", 1024), ("low", 1024, False))
        self.assertEqual(msgs[-1][dl_effort.STICKY_MARK], "low")

    def test_a_lower_pick_keeps_the_higher_level_with_its_own_budget(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "medium"}, {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, "low", 1024), ("medium", 1024, True))
        self.assertEqual(msgs[-1][dl_effort.STICKY_MARK], "medium")

    def test_thinking_off_under_a_thinking_level_thinks_briefly(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "user", "content": "good morning"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, "none", 0), ("high", dl_effort.STICKY_NONE_BUDGET, True))

    def test_an_explicit_level_without_a_budget_gets_its_tier(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "user", "content": "b"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, "low", 0), ("high", dl_effort.budget_for("low"), True))

    def test_medium_and_high_are_one_level(self):
        # lean thinking alternates them; on Qwen4 both are "high", so nothing is kept
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "tool", "content": "r"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, "medium", 2048), ("medium", 2048, False))

    def test_going_up_is_allowed(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "none"}, {"role": "user", "content": "b"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, "high", 4096), ("high", 4096, False))

    def test_the_servers_own_level_is_left_alone(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "user", "content": "b"}]
        self.assertEqual(dl_effort.sticky_effort(msgs, None, 0), (None, 0, False))
        self.assertNotIn(dl_effort.STICKY_MARK, msgs[-1])


class Profiles(unittest.TestCase):
    """The settings come from a model's profile, as on the live PC (~/.config/dl-ai/models/<model>.json)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()           # conftest.py gives each test its own folder; run alone, this one
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for mod in {dl_profile, dl_mcp.dl_profile, dl_cli.dl_profile}:
            p = mock.patch.object(mod, "profiles_dir", lambda d=d: d)
            p.start()
            self.addCleanup(p.stop)
        (d / "sticky-model.json").write_text(json.dumps({"settings": {"DL_EFFORT_STICKY": 1, "DL_MCP_IDLE_TURNS": 0}}))
        env = {k: v for k, v in os.environ.items() if k not in ("DL_EFFORT_STICKY", "DL_MCP_IDLE_TURNS")}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        dl_profile.reset()
        self.addCleanup(dl_profile.reset)

    def send(self, messages, effort, budget):
        sent, notes = [], []
        with mock.patch.object(dl_cli, "fit_context", return_value=False), \
                mock.patch.object(dl_cli, "stream_chat_turn",
                                  side_effect=lambda **k: sent.append((k["effort"], k["budget"])) or {"ok": True}):
            dl_cli.chat_turn_in_context(messages, "http://127.0.0.1:1", "", [], emit=notes.append, effort=effort,
                                        budget=budget)
        return sent[0], [n["text"] for n in notes if n.get("type") == "notice"]

    def test_a_sticky_profile_keeps_the_level_and_says_so_once_a_turn(self):
        dl_profile.use_model("sticky-model")
        msgs = [{"role": "user", "content": "explain", "dl_effort_sent": "high"}, {"role": "assistant", "content": "x"},
                {"role": "user", "content": "thanks"}]
        sent, notes = self.send(msgs, "none", 0)
        self.assertEqual(sent, ("high", dl_effort.STICKY_NONE_BUDGET))
        self.assertEqual(len(notes), 1)
        self.assertIn("kept at high", notes[0])
        msgs.append({"role": "tool", "content": "result"})            # the next round of the same turn: no second notice
        sent, notes = self.send(msgs, "none", 0)
        self.assertEqual(sent, ("high", dl_effort.STICKY_NONE_BUDGET))
        self.assertEqual(notes, [])

    def test_other_models_send_the_level_they_pick(self):
        dl_profile.use_model("another-model")
        msgs = [{"role": "user", "content": "explain", "dl_effort_sent": "high"}, {"role": "user", "content": "thanks"}]
        self.assertEqual(self.send(msgs, "none", 0), (("none", 0), []))
        self.assertNotIn(dl_effort.STICKY_MARK, msgs[-1])

    def test_unused_mcp_servers_stay_on_with_idle_turns_0(self):
        dl_profile.use_model("sticky-model")
        r = registry()
        try:
            r.route("translate it")
            for text in ("something else", "and more", "and more again"):
                r.tick()
                r.route(text)
            r.tick()
            self.assertIn("deepl", r.enabled)
        finally:
            r.close()

    def test_other_models_still_turn_unused_servers_off(self):
        dl_profile.use_model("another-model")
        r = registry()
        try:
            r.route("translate it")
            for text in ("something else", "and more"):
                r.tick()
                r.route(text)
            r.tick()
            self.assertNotIn("deepl", r.enabled)
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()
