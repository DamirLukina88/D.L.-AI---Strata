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


if __name__ == "__main__":
    unittest.main()
