"""tools/test_q4_reuse_report.py - the reuse report reads the server's log, old lines and new.

    cd tools && ../.venv/bin/python -m pytest -q test_q4_reuse_report.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import q4_reuse_report as r  # noqa: E402

H = "2026-12-06T10:{}+01:00 pc strata[1]: [strata] "

OLD = [H.format("44:31") + "reading the prompt: 1,024 of 29,262 tokens, 1 s so far",
       H.format("44:32") + "reading the prompt: 2,048 of 29,262 tokens, 3 s so far",
       H.format("45:10") + "reading the prompt: 28,672 of 29,262 tokens, 40 s so far",
       H.format("45:12") + "thinking: 6 of budget 1024 (max 36266) tokens, 24.0 tok/s, 41 s",
       H.format("45:28") + "thinking budget reached (1024 tokens): wrapping up the thinking",
       H.format("45:31") + "thinking: 1042 of max 36266 tokens, 55.9 tok/s, 59 s",
       H.format("46:08") + "thinking: 1042 of max 36266 tokens, 18.6 tok/s, 97 s",
       H.format("46:11") + "answering: 1050 of max 36266 tokens, 17.9 tok/s, 99 s",
       H.format("46:11") + "done: 1106 tokens in 100 s (63.4 tok/s) (stop, cancel=False)",
       H.format("46:30") + "reading the prompt: 19,345 of 20,191 tokens, 1 s so far",
       H.format("46:31") + "reading the prompt: 20,191 of 20,191 tokens, 3 s so far",
       H.format("46:35") + "done: 358 tokens in 8 s (62.9 tok/s) (stop, cancel=False)"]

NEW = [H.format("50:01") + "reading the prompt: 1,024 of 6,000 tokens, 1 s so far",
       H.format("50:02") + "reading the prompt: 2,048 of 6,000 tokens, 3 s so far",
       H.format("50:06") + "reading the prompt: 6,000 of 6,000 tokens, 8 s so far",
       H.format("50:20") + "thinking budget reached (1024 tokens): wrapping up the thinking",
       H.format("50:30") + "done: 1200 tokens in 30 s (60.0 tok/s) (stop, cancel=False), expert cache 90.0% hit, "
                           "reused 0/6000 + 7040/7055 prompt tokens"]


class Report(unittest.TestCase):
    def test_old_lines_estimate_the_reuse_and_time_the_wrap_up(self):
        a, b = r.parse(OLD)
        first, wrap = a.legs
        self.assertEqual((first.prompt, first.reused, first.read_s, first.full), (29262, 0, 40, True))
        self.assertEqual(wrap.pause_s, 43)                   # from the budget line until the count moved
        self.assertEqual(b.legs[0].reused, 18321)
        self.assertFalse(b.legs[0].full)
        self.assertIn("1 full re-reads (40 s)", r.report([a, b]))
        self.assertIn("1 wrap-up pauses of 5 s or more (43 s)", r.report([a, b]))

    def test_new_lines_give_each_pass_exactly(self):
        (q,) = r.parse(NEW)
        self.assertEqual([(x.prompt, x.reused, x.read, x.read_s) for x in q.legs],
                         [(6000, 0, 6000, 8), (7055, 7040, 15, 0)])
        self.assertFalse(any(x.estimated for x in q.legs))
        out = r.report([q])
        self.assertIn("2 passes", out)
        self.assertIn("1 full re-reads (8 s), 0 of them inside a reply", out)


if __name__ == "__main__":
    unittest.main()
