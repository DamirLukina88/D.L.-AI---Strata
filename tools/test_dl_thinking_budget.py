"""tools/test_dl_thinking_budget.py - DL_THINKING_BUDGET (a model's profile; Qwen4-35B-A3B, 2026-12-07): one thinking
budget for every level instead of 1024 / 2048 / 4096.

A Qwen4 round cut at its budget ended with the server's wrap-up sentence, the model kept it in the conversation, and
later rounds copied the pattern ("hmm hmm ...") until the cut came again.  No model, no network.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_thinking_budget.py
"""
from __future__ import annotations

import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dl_effort  # noqa: E402


class ThinkingBudget(unittest.TestCase):
    def test_without_the_setting_the_tiers(self):
        with mock.patch.dict(os.environ, {"DL_THINKING_BUDGET": ""}):
            self.assertIsNone(dl_effort.profile_budget())
            self.assertEqual([dl_effort.budget_for(x) for x in ("low", "medium", "high")], [1024, 2048, 4096])

    def test_one_budget_for_every_thinking_level(self):
        with mock.patch.dict(os.environ, {"DL_THINKING_BUDGET": "16384"}):
            self.assertEqual([dl_effort.budget_for(x) for x in ("low", "medium", "high", "unknown")], [16384] * 4)
            self.assertEqual(dl_effort.budget_for("none"), 0)                     # off stays off
            self.assertEqual(dl_effort.budget_for("high", {"high": 8192}), 8192)  # a caller's own caps win

    def test_zero_means_no_budget_and_junk_means_the_tiers(self):
        with mock.patch.dict(os.environ, {"DL_THINKING_BUDGET": "0"}):
            self.assertEqual(dl_effort.budget_for("medium"), 0)
        with mock.patch.dict(os.environ, {"DL_THINKING_BUDGET": "lots"}):
            self.assertEqual(dl_effort.budget_for("medium"), 2048)

    def test_small_talk_under_a_thinking_sentence_is_not_cut_short_either(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "assistant", "content": "b"},
                {"role": "user", "content": "thanks"}]
        with mock.patch.dict(os.environ, {"DL_THINKING_BUDGET": "16384"}):
            self.assertEqual(dl_effort.sticky_effort(msgs, "none", 0), ("high", 16384, True))
        msgs[-1].pop(dl_effort.STICKY_MARK)
        with mock.patch.dict(os.environ, {"DL_THINKING_BUDGET": ""}):
            self.assertEqual(dl_effort.sticky_effort(msgs, "none", 0), ("high", dl_effort.STICKY_NONE_BUDGET, True))

    def test_the_qwen4_profile_sets_it(self):
        prof = json.loads((HERE / "model-profiles" / "qwen4-35b-a3b-compact.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(int(prof["settings"]["DL_THINKING_BUDGET"]), 8192)
        for other in ("qwen3.8-flash-next-coder-iq1_m.json", "_default.json"):   # the coder keeps its tiers
            p = json.loads((HERE / "model-profiles" / other).read_text(encoding="utf-8"))
            self.assertNotIn("DL_THINKING_BUDGET", p.get("settings", {}))


if __name__ == "__main__":
    unittest.main()
