"""Unit tests for Strata v0.2.45 Lane 1 serve/tool-call/vision fixes.

Upstream's test file (v0.2.46), ported in part: only the tests of the fixes this server takes (#11587/#11596 markup
hold and dead tail, 72c380c14 inline backticks).  The rest test code this fork does not have (Muse, the encode lock
of PR #11650, the reasoning restore of #11466/#11656, the vision budget alias, prefix aliases, structured.py's A23)."""

from __future__ import annotations

import unittest

from serve import frontend
from serve.service import ToolMarkupHold, dead_markup_tail, markup_names, tool_retry_note


class ServeFixesTests(unittest.TestCase):
    def test_11587_and_11596_markup_hold_and_dead_tail(self):
        # Mid-line <tool_call> (#11596)
        mid = "Let me run it.<tool_call>\n<function=powersshell>\n</function>\n</tool_call>"
        self.assertIsNotNone(dead_markup_tail(mid))
        hold = ToolMarkupHold(True)
        evs = hold.push([frontend.Event("content", mid)])
        self.assertEqual([e.text for e in evs], ["Let me run it."])
        self.assertTrue(bool(hold.held))
        self.assertTrue(hold.text.startswith("<tool_call>"))

        # NemoChonk malformed [TOOL_CALLS] (#11587)
        bad_nemo = '[TOOL_CALLS]todo[ARGS]{"action": "create", "tasks": [{"a": 1}}, {"b": 2}]}'
        self.assertIsNotNone(dead_markup_tail(bad_nemo))
        self.assertEqual(markup_names(bad_nemo), ["todo"])
        note = tool_retry_note("unreadable", [], ["todo"], None, form="nemochonk")
        self.assertIn("[TOOL_CALLS]TOOL_NAME[ARGS]", note)

    # This fork's own test for 72c380c14 (upstream's commit came without one).
    def test_inline_backtick_tags_are_prose_72c380c14(self):
        prose = "Write `<tool_call>` before the JSON and `</tool_call>` after it."
        self.assertIsNone(dead_markup_tail(prose))
        hold = ToolMarkupHold(True)
        evs = hold.push([frontend.Event("content", prose)])
        self.assertEqual("".join(e.text for e in evs), prose)
        self.assertFalse(hold.held)
        # a real mid-line opener after a closed inline span still holds
        both = "Use `<tool_call>` tags. <tool_call>\n<function=run>\n</function>\n</tool_call>"
        self.assertEqual(dead_markup_tail(both), (both.index("<tool_call>\n"), "unreadable"))
        hold = ToolMarkupHold(True)
        evs = hold.push([frontend.Event("content", both)])
        self.assertEqual("".join(e.text for e in evs), "Use `<tool_call>` tags. ")


if __name__ == "__main__":
    unittest.main()
