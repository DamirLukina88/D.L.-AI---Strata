"""tools/test_dl_review_actions.py - tests for request_actions formatting and now_line formatting."""
import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")   # the shared memory store stays out of these tests

import re
import unittest
from pathlib import Path
from unittest import mock

import dl_cli


class ReviewActionsTest(unittest.TestCase):
    def test_now_line_includes_tomorrow(self):
        line = dl_cli.now_line()
        self.assertTrue(line.startswith("[Now: "))
        self.assertIn("— sutra: ", line)
        self.assertTrue(line.endswith("]"))
        # Verify NOW_PREFIX strips it
        stripped = dl_cli.NOW_PREFIX.sub("", line + "\nHello")
        self.assertEqual(stripped, "Hello")

    def test_request_actions_prioritizes_external_and_truncates_edits(self):
        messages = [
            {"role": "user", "content": "Fetch weather and send email"},
        ]
        # Simulate 30 long replace_file_content calls
        for i in range(30):
            tc_id = f"call_{i}"
            messages.append({
                "role": "assistant",
                "tool_calls": [{
                    "id": tc_id,
                    "function": {
                        "name": "replace_file_content",
                        "arguments": f'{{"TargetFile": "weather/page.html", "TargetContent": "long string {i} " * 20, "ReplacementContent": "new string {i} " * 20}}'
                    }
                }]
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tc_id,
                "content": f"Successfully updated weather/page.html with long output {i} " * 10
            })

        # Finally, a send_mail call
        messages.append({
            "role": "assistant",
            "tool_calls": [{
                "id": "call_send",
                "function": {
                    "name": "proton__send_mail",
                    "arguments": '{"to": "user@example.com", "html_file": "weather/page.html"}'
                }
            }]
        })
        messages.append({
            "role": "tool",
            "tool_call_id": "call_send",
            "content": "Sent from agent@example.com to user@example.com: Weather in Zagreb"
        })

        res = dl_cli.request_actions(messages, limit=3000)
        self.assertLessEqual(len(res), 3010)
        # proton__send_mail must be present and appear near the top
        self.assertIn("proton__send_mail", res)
        lines = res.splitlines()
        self.assertTrue(any("proton__send_mail" in l for l in lines[:3]), lines[:3])


    def test_over_the_limit_the_first_and_last_calls_stay(self):
        """2026-12-07, the 3D-printer turn: the cut list lost the camera snapshots, and the reviewer said they were never
        taken."""
        messages = [{"role": "user", "content": "what is the status of the 3d printers"}]
        for i in range(40):
            name = "homeassistant__get_camera_snapshot" if i == 39 else "homeassistant__list_entities"
            messages.append({"role": "assistant", "tool_calls": [{"id": f"c{i}", "function": {
                "name": name, "arguments": f'{{"search": "printer {i}"}}'}}]})
            messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"result {i} " + "x" * 600})
        res = dl_cli.request_actions(messages, limit=3000, result_chars=400)
        self.assertLessEqual(len(res), 3000)
        lines = res.splitlines()
        self.assertIn("printer 0", lines[0])
        self.assertIn("homeassistant__get_camera_snapshot", lines[-1])
        self.assertTrue(any(re.match(r"\[\.\.\. \d+ more tool call\(s\) here", l) for l in lines))
        self.assertIn("x" * 300, res)                           # results longer than 200 characters


class ReviewOnlyForWhatAReviewerReads(unittest.TestCase):
    """2026-12-07: two camera snapshots copied into the workspace to be looked at set off a code review."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir()
        p = mock.patch.object(dl_cli, "CHECKPOINT_DIR", Path(self.tmp.name) / "cps")
        p.start()
        self.addCleanup(p.stop)

    def run_checks(self, files):
        cps = dl_cli.Checkpoints(self.ws)
        cps.take("request start")
        start = cps.head
        for name, data in files.items():
            (self.ws / name).write_bytes(data)
        cps.take("round 1: run_command")
        state = {"changes": dl_cli.RequestChanges(self.ws), "pages": {}, "cps": cps, "cp_start": start}
        reviews = []
        msgs = [{"role": "user", "content": "[Now: x]\nwhat is the status of the 3d printers"}]
        with mock.patch.object(dl_cli, "stream_chat_turn",
                               side_effect=lambda *a, **k: reviews.append(1) or {"content": "NO PROBLEMS"}), \
                mock.patch.dict("os.environ", {"DL_BROWSER_CHECK": "0", "DL_EVIDENCE": "0", "DL_REVIEW": "1"}):
            dl_cli.finish_checks(state, msgs, "Both printers are idle.", "act", self.ws, {"yolo": True}, "u", "k")
        return reviews

    def test_pictures_alone_get_no_review(self):
        if not dl_cli.Checkpoints(self.ws).head and dl_cli.Checkpoints(self.ws).off:
            self.skipTest("no jj")
        self.assertEqual(self.run_checks({"top_a1.jpg": b"\xff\xd8a", "bottom_a1.PNG": b"\x89PNGb"}), [])

    def test_a_text_file_with_them_still_does(self):
        self.assertEqual(len(self.run_checks({"top_a1.jpg": b"\xff\xd8a", "notes.py": b"x = 1\n"})), 1)


class ReviewBeforeAnEmail(unittest.TestCase):
    """2026-12-09: Ray mailed weather-hourly.html, the end review then found a mismatch, and a corrected second email
    followed.  An email that attaches a file changed in this request waits for the review (the user's choice)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)
        (self.ws / "old.txt").write_text("unchanged\n")
        self.changes = dl_cli.RequestChanges(self.ws)
        self.changes.before_tool("write_to_file", {"TargetFile": "page.html"})
        (self.ws / "page.html").write_text("<p>Rain at 19:00</p>\n")
        self.state = {"changes": self.changes, "pages": {}}
        self.msgs = [{"role": "user", "content": "[Now: x]\nmake the page and email it to me"}]
        self.reviews = []
        self.answer = "NO PROBLEMS"
        p = mock.patch.object(dl_cli, "stream_chat_turn",
                              side_effect=lambda *a, **k: self.reviews.append(1) or {"content": self.answer})
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict("os.environ", {"DL_REVIEW": "1", "DL_BROWSER_CHECK": "0", "DL_EVIDENCE": "0"})
        e.start()
        self.addCleanup(e.stop)

    def send(self, args, tool="send_mail"):
        return dl_cli.review_before_send(self.state, self.msgs, self.ws, tool, args, "u", "k")

    def test_findings_hold_the_email(self):
        self.answer = "- The summary says no rain, the table has rain at 19:00."
        out = self.send({"to": "me@example.invalid", "attachments": ["page.html"]})
        self.assertIn("the email was NOT sent", out)
        self.assertIn("rain at 19:00", out)
        self.assertEqual(len(self.reviews), 1)

    def test_no_findings_let_it_go_and_the_end_review_does_not_repeat_it(self):
        self.assertIsNone(self.send({"attachment": "page.html"}))
        self.assertEqual(len(self.reviews), 1)
        dl_cli.finish_checks(self.state, self.msgs, "Sent.", "act", self.ws, {"yolo": True}, "u", "k")
        self.assertEqual(len(self.reviews), 1)               # the same changes are not reviewed twice

    def test_a_fix_after_the_review_is_reviewed_again(self):
        self.answer = "- wrong summary"
        self.assertIsNotNone(self.send({"attachments": "page.html"}))
        (self.ws / "page.html").write_text("<p>Rain at 19:00, summary fixed</p>\n")
        self.answer = "NO PROBLEMS"
        self.assertIsNone(self.send({"attachments": "page.html"}))
        self.assertEqual(len(self.reviews), 2)

    def test_no_review_without_a_changed_attachment(self):
        self.assertIsNone(self.send({"to": "me@example.invalid", "body": "hi"}))
        self.assertIsNone(self.send({"attachments": ["old.txt"]}))
        self.assertIsNone(self.send({"attachments": ["page.html"]}, tool="search_mail"))
        self.assertEqual(self.reviews, [])

    def test_at_most_presend_max_reviews_per_request(self):
        self.answer = "- still wrong"
        for i in range(dl_cli.PRESEND_MAX):
            (self.ws / "page.html").write_text(f"<p>try {i}</p>\n")
            self.assertIsNotNone(self.send({"attachments": "page.html"}))
        (self.ws / "page.html").write_text("<p>try again</p>\n")
        self.assertIsNone(self.send({"attachments": "page.html"}))
        self.assertEqual(len(self.reviews), dl_cli.PRESEND_MAX)

    def test_dispatch_holds_the_send_before_the_card(self):
        registry = mock.Mock(active=True, routes={"proton__send_mail": ("proton", "send_mail")})
        registry.owns.return_value = True
        registry.leak.return_value = None
        registry.words_refusal.return_value = None
        ctx = {"mcp": registry, "user_text": "email it", "task_text": "", "yolo": True,
               "presend_review": lambda tool, args: "Error: the email was NOT sent." if tool == "send_mail" else None}
        out = dl_cli.dispatch_dl_tool("proton__send_mail", {"attachments": "page.html"}, self.ws, session_context=ctx)
        self.assertIn("NOT sent", out)
        registry.call.assert_not_called()

if __name__ == "__main__":
    unittest.main()
