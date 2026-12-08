#!/usr/bin/env python3
"""The DeepSeek helper (tools/dl_advisor.py): when it asks, what it sends, the card, the limits and the loop hook.
No network: a fake MCP registry stands in for the deepseek server."""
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
import dl_advisor as A  # noqa: E402
import dl_cli as cli  # noqa: E402

FAIL = "FAIL tetris clears 4 rows, +800 x level, level 2\n12 passed, 1 failed\n[Command exited with code 1]"


class FakeRegistry:
    """The parts of dl_mcp.McpRegistry the helper uses."""

    def __init__(self, answer="Root cause: the test adds hard-drop points. Fix the expectation.\n\n[model: deepseek-flash]",
                 ask=True, leak=None):
        self.active, self.catalog, self.on = True, {"deepseek": object()}, False
        self.answer, self.ask, self.leak_text = answer, ask, leak
        self.calls = []

    def owns(self, name):
        return self.on and name == A.TOOL

    def revive(self, name):
        return False

    def enable(self, name, why=""):
        self.on = True
        return "deepseek is on"

    def leak(self, args):
        return self.leak_text

    def approval(self, name, args):
        return ("deepseek: deepseek_reason(...)", "sends this text to DeepSeek's cloud", False) if self.ask else None

    def call(self, name, args, mode="act", cancel=None):
        self.calls.append(args)
        return self.answer


def stuck_advisor(**ctx):
    a = A.Advisor({"effort_auto": True, "effort": "high", "user_text": "build tetris", **ctx})
    for _ in range(3):
        a.note_result("run_command", {"CommandLine": "node tetris.test.js"}, FAIL)
        a.end_round()
    return a


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.dict(os.environ, {"DL_ADVISOR": "1", "DL_ADVISOR_LOG": str(Path(self.tmp.name) / "advisor.jsonl")})
        p.start()
        self.addCleanup(p.stop)
        q = patch.object(A, "LOG", Path(self.tmp.name) / "advisor.jsonl")
        q.start()
        self.addCleanup(q.stop)

    def log(self):
        f = Path(self.tmp.name) / "advisor.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []


class WhenItAsks(Env):
    def test_off_unless_switched_on(self):
        with patch.dict(os.environ, {"DL_ADVISOR": "0"}):
            self.assertIsNone(stuck_advisor().stuck())

    def test_same_failure_three_times_asks(self):
        why = stuck_advisor().stuck()
        self.assertIsNotNone(why)
        self.assertIn("same failure came back 3 times", why[0])

    def test_numbers_in_the_failure_do_not_hide_the_repeat(self):
        a = A.Advisor({"effort": "high"})
        for n in (3, 4, 5):
            a.note_result("run_command", {}, f"FAIL row {n} expected {n * 2}\n[Command exited with code 1]")
        self.assertEqual(len(a.sigs), 1)

    def test_different_errors_without_a_fail_line_differ(self):
        a = A.failure_signature("Stderr:\nSyntaxError-free but: cannot find marker A\n[Command exited with code 1]")
        b = A.failure_signature("Stderr:\nwrote 0 bytes to out.js\n[Command exited with code 1]")
        self.assertNotEqual(a, b)
        self.assertEqual(A.failure_signature("Stderr:\ncannot find marker at line 12\n[Command exited with code 1]"), A.failure_signature("Stderr:\ncannot find marker at line 40\n[Command exited with code 2]"))
        self.assertIsNone(A.failure_signature("all good\n[Command exited with code 0]"))

    def test_thinking_on_high_comes_first(self):
        self.assertIsNone(stuck_advisor(effort="low").stuck())

    def test_fixed_effort_may_ask(self):
        self.assertIsNotNone(stuck_advisor(effort_auto=False, effort="medium").stuck())

    def test_progress_is_not_stuck(self):
        a = A.Advisor({"effort": "high"})
        for out in ("3 failed\nFAIL a\nFAIL b\nFAIL c", "FAIL a\nFAIL b", "FAIL a", "all 40 passed\n[Command exited with code 0]"):
            a.note_result("run_command", {}, out)
            a.end_round()
        self.assertEqual(a.last_progress, 3)
        self.assertIsNone(a.stuck())

    def test_stall_rule(self):
        a = A.Advisor({"effort": "high"})
        for i in range(13):
            a.note_result("run_command", {}, f"Error: case {'abcdefghijklm'[i]} differs" if i % 4 == 0 else "ok")
            a.end_round()
        why = a.stuck()
        self.assertIsNotNone(why)
        self.assertEqual(why[1], "stall")

    def test_two_loops_ask(self):
        a = A.Advisor({"effort": "high"})
        a.note_result("run_command", {}, FAIL)
        a.note_raise("thinking loop")
        a.note_raise("repeated tool call")
        self.assertEqual(a.stuck()[1], "loops")

    def test_browser_repeats_are_not_circles(self):
        a = A.Advisor({"effort": "high"})
        a.note_result("run_command", {}, FAIL)
        for t in ("playwright__browser_navigate", "playwright__browser_press_key", "playwright__browser_snapshot"):
            a.note_raise("repeated tool call", t)
        self.assertIsNone(a.stuck())
        a.note_raise("repeated tool call", "run_command")
        a.note_raise("thinking loop")
        self.assertEqual(a.stuck()[1], "loops")

    def test_repeated_calls_need_a_recent_failure(self):
        a = A.Advisor({"effort": "high"})
        a.note_raise("repeated tool call", "run_command")
        a.note_raise("repeated tool call", "run_command")
        self.assertIsNone(a.stuck())
        a.note_raise("thinking loop")                  # one thinking loop with a repeated call: still no failure
        self.assertIsNone(a.stuck())

    def test_two_thinking_loops_ask_without_a_failure(self):
        a = A.Advisor({"effort": "high"})              # 2026-12-06 19:35: loops on a test that never ran
        a.note_raise("thinking loop")
        self.assertIsNone(a.stuck())
        a.note_raise("thinking loop")
        self.assertEqual(a.stuck()[1], "loops")

    def test_repeats_far_apart_are_not_circles(self):
        a = A.Advisor({"effort": "high"})            # 2026-11-15: repeats 73 rounds apart in a run that edited fine
        a.note_raise("repeated tool call", "run_command")
        for _ in range(40):
            a.end_round()
        a.note_result("run_command", {}, FAIL)
        a.note_raise("repeated tool call", "run_command")
        self.assertIsNone(a.stuck())
        a.end_round()
        a.note_raise("repeated tool call", "run_command")
        self.assertEqual(a.stuck()[1], "loops")

    def test_limits(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        why = a.stuck()
        self.assertTrue(a.consult(reg, *why))
        self.assertIsNone(a.stuck())                          # the same failure is asked once
        for _ in range(3):
            a.note_result("run_command", {}, "FAIL another thing\n[Command exited with code 1]")
            a.end_round()
        self.assertIsNone(a.stuck())                          # cooldown: 10 rounds
        for _ in range(10):
            a.end_round()
        self.assertIsNotNone(a.stuck())
        with patch.dict(os.environ, {"DL_ADVISOR_MAX": "1"}):
            self.assertIsNone(a.stuck())


class FlashThenPro(Env):
    def test_first_consult_is_flash_then_pro_once(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        why = a.stuck()
        self.assertEqual(why[2], A.FLASH)
        a.consult(reg, *why)
        self.assertEqual(reg.calls[0]["model"], "auto")
        for _ in range(6):                                    # Flash's advice did not help
            a.note_result("run_command", {}, FAIL)
            a.end_round()
        why = a.stuck()
        self.assertEqual(why[2], A.PRO)
        self.assertIn("after Flash's advice", why[0])
        reg.answer = "Use the board copy.\n\n[model: deepseek-v4-pro]"
        self.assertIn("deepseek-v4-pro", a.consult(reg, *why))
        self.assertEqual(reg.calls[1]["model"], "deepseek-v4-pro")
        for _ in range(12):
            a.note_result("run_command", {}, FAIL)
            a.end_round()
        why = a.stuck()
        self.assertTrue(why is None or why[2] == A.FLASH)     # at most one Pro consult per request

    def test_pro_brief_carries_flashs_advice(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        a.consult(reg, *a.stuck())
        self.assertNotIn("Advice already given", reg.calls[0]["prompt"])
        for _ in range(6):
            a.note_result("run_command", {}, FAIL)
            a.end_round()
        a.consult(reg, *a.stuck())
        pro = reg.calls[1]["prompt"]
        self.assertIn("Advice already given (deepseek-flash", pro)
        self.assertIn("Root cause: the test adds hard-drop points", pro)
        self.assertLessEqual(len(pro), A.BRIEF_MAX)
        self.assertNotIn("advice", self.log()[0])            # the advice text stays out of the log

    def test_no_pro_when_flash_helped(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        a.consult(reg, *a.stuck())
        a.note_result("run_command", {}, "all 30 passed\n[Command exited with code 0]")
        for _ in range(7):
            a.end_round()
        self.assertIsNone(a.stuck())


class PlanReview(Env):
    def test_pro_reviews_the_plan(self):
        a, reg = A.Advisor({"user_text": "make tetris", "yolo": True}), FakeRegistry(
            answer="- Step 4 needs a test before step 5\n\n[model: deepseek-v4-pro]")
        note = a.review_plan(reg, "1. write the file\n2. test it")
        sent = reg.calls[0]
        self.assertEqual(sent["model"], "deepseek-v4-pro")
        self.assertIn("1. write the file", sent["prompt"])
        self.assertIn("make tetris", sent["prompt"])
        self.assertEqual(sent["system"], A.PLAN_SYSTEM)
        self.assertTrue(note.startswith("[D.L. CLI] Before the user approves it"))
        self.assertIn("Step 4 needs a test", note)

    def test_plan_review_can_be_off(self):
        with patch.dict(os.environ, {"DL_ADVISOR_PLAN_REVIEW": "0"}):
            self.assertIsNone(A.Advisor({"yolo": True}).review_plan(FakeRegistry(), "1. x"))

    def test_plan_review_card_outside_yolo(self):
        cards = []
        self.assertIsNone(A.Advisor({}).review_plan(FakeRegistry(), "1. x", approve=lambda k, s, r: cards.append(s) or False))
        self.assertTrue(cards)


class FinalReview(Env):
    """A plan run that says it is done: Pro reviews it, sends it back until it passes, at most 5 rounds."""

    def run_plan(self, answers, edit_each_time=True, max_turns=30):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir(exist_ok=True)
        plan = ws / "PLAN.md"
        plan.write_text("# Plan\n\n## Progress\n\n- [x] write game.js\n")
        reg = FakeRegistry()
        reg.route = lambda *a, **k: []
        reg.tick = lambda: None
        replies = iter(answers)
        reg.call = lambda name, args, mode="act", cancel=None: reg.calls.append(args) or next(replies)
        n = 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            last = str(messages[-1].get("content", ""))
            if messages[-1].get("role") == "tool" or n > 1 and not edit_each_time:
                return reply("Done: game.js written and tested.")
            if n == 1 or (edit_each_time and last.startswith("[D.L. CLI] A final review")):
                return reply("", call(n, "write_to_file", {"TargetFile": str(ws / "game.js"),
                                                           "CodeContent": f"let v = {n};\n", "Overwrite": True}))
            return reply("Done: game.js written and tested.")

        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nexecute the plan"}]
        notes = []
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high",
               "effort_auto": False, "user_text": "execute the plan", "mcp": reg, "plan_file": str(plan),
               "emit": lambda e: notes.append(e.get("text", "")) if e.get("type") == "notice" else None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=max_turns, session_context=ctx)
        return reg, msgs, notes

    def test_fix_then_pass(self):
        reg, msgs, notes = self.run_plan(["VERDICT: FIX\nMust fix:\n- game.js: v is wrong\n\n[model: deepseek-v4-pro]",
                                          "VERDICT: PASS\n\n[model: deepseek-v4-pro]"])
        self.assertEqual(len(reg.calls), 2)
        self.assertEqual(reg.calls[0]["model"], "deepseek-v4-pro")
        self.assertEqual(reg.calls[0]["system"], A.FINAL_SYSTEM)
        self.assertIn("## File game.js", reg.calls[0]["prompt"])
        self.assertIn("- [x] write game.js", reg.calls[0]["prompt"])
        sent_back = [m for m in msgs if str(m.get("content", "")).startswith("[D.L. CLI] A final review")]
        self.assertEqual(len(sent_back), 1)
        self.assertIn("round 1 of at most 5", sent_back[0]["content"])
        self.assertTrue(any("passed in round 2" in t for t in notes))

    def test_stops_when_nothing_changed(self):
        reg, msgs, notes = self.run_plan(["VERDICT: FIX\nMust fix:\n- a bug\n\n[model: deepseek-v4-pro]"] * 3,
                                         edit_each_time=False)
        self.assertEqual(len(reg.calls), 1)
        self.assertTrue(any("nothing changed since the last review" in t for t in notes))

    def test_at_most_five_rounds(self):
        reg, msgs, notes = self.run_plan(["VERDICT: FIX\nMust fix:\n- still wrong\n\n[model: deepseek-v4-pro]"] * 9,
                                         max_turns=40)
        self.assertEqual(len(reg.calls), 5)
        self.assertTrue(any("stopped after 5 rounds" in t for t in notes))

    def test_no_review_without_a_plan(self):
        a = A.Advisor({"yolo": True})
        with patch.dict(os.environ, {"DL_ADVISOR_FINAL": "0"}):
            self.assertEqual(a.final_review(FakeRegistry(), "p", "r", {}, 1), ("skip", None))

    def test_big_files_are_cut_to_the_budget(self):
        reg = FakeRegistry(answer="VERDICT: PASS\n\n[model: deepseek-v4-pro]")
        verdict, _ = A.Advisor({"yolo": True}).final_review(reg, "plan", "done", {"a.js": "x" * 50000, "b.js": "y" * 50000}, 1)
        self.assertEqual(verdict, "pass")
        self.assertLessEqual(len(reg.calls[0]["prompt"]), 60500)
        self.assertIn("file cut", reg.calls[0]["prompt"])


class FinalReviewFiles(Env):
    """2026-11-15: two stale scripts in /tmp, the plan and a file of the user's filled the final review's brief
    before the game itself, and the reviewer asked for the user's file to be removed."""

    def test_project_files_first_no_plan_nothing_outside_the_workspace(self):
        ws = Path(self.tmp.name) / "ws_final"
        (ws / "tetris").mkdir(parents=True)
        for name in ("tetris/index.html", "PLAN.md", "LAPTOP-SETUP.md", "tetris.test.js"):
            (ws / name).write_text("x")
        changed = [Path("/tmp/model.js"), Path("/tmp/selftest.js"), ws / "PLAN.md", ws / "tetris" / "index.html"]
        via_cps = ["LAPTOP-SETUP.md", "PLAN.md", "tetris.test.js", "tetris/index.html"]
        self.assertEqual(cli.final_review_files(ws, changed, via_cps, str(ws / "PLAN.md")),
                         ["tetris/index.html", "LAPTOP-SETUP.md", "tetris.test.js"])

    def test_the_reviewer_is_told_not_to_ask_for_files_to_be_removed(self):
        self.assertIn("never ask for a file to be deleted", A.FINAL_SYSTEM)


class WhatItSends(Env):
    def test_brief_and_note(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        note = a.consult(reg, *a.stuck(), diff="--- a/tetris.html\n+++ b/tetris.html\n-x\n+y")
        sent = reg.calls[0]
        self.assertIn("build tetris", sent["prompt"])
        self.assertIn("FAIL tetris clears 4 rows", sent["prompt"])
        self.assertIn("+++ b/tetris.html", sent["prompt"])
        self.assertIn("node tetris.test.js", sent["prompt"])
        self.assertFalse(sent["include_thinking"])
        self.assertFalse(sent["web"])
        self.assertLessEqual(len(sent["prompt"]), A.BRIEF_MAX)
        self.assertTrue(note.startswith("[D.L. CLI] You were stuck"))
        self.assertIn("Root cause: the test adds hard-drop points", note)
        self.assertIn("deepseek-flash", note)
        self.assertNotIn("[model:", note)
        self.assertEqual(self.log()[0]["result"], "ok")

    def test_card_outside_yolo(self):
        a, reg, cards = stuck_advisor(), FakeRegistry(), []
        note = a.consult(reg, *a.stuck(), approve=lambda k, s, r: cards.append(r) or False)
        self.assertIsNone(note)
        self.assertEqual(reg.calls, [])
        self.assertIn("DeepSeek helper", cards[0])
        self.assertEqual(self.log()[0]["result"], "denied by the user")

    def test_yolo_needs_no_card(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        self.assertTrue(a.consult(reg, *a.stuck(), approve=lambda *x: self.fail("no card in YOLO")))

    def test_credential_blocked(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry(leak="error: BLOCKED")
        self.assertIsNone(a.consult(reg, *a.stuck()))
        self.assertEqual(reg.calls, [])

    def test_api_error_is_reported_not_injected(self):
        a, reg, notes = stuck_advisor(yolo=True), FakeRegistry(answer="DeepSeek API Error: every model failed"), []
        self.assertIsNone(a.consult(reg, *a.stuck(), emit=notes.append))
        self.assertTrue(any("failed" in n["text"] for n in notes))

    def test_empty_balance_pauses_the_helper(self):
        A._PAUSE.update(until=0.0, why="")
        self.addCleanup(A._PAUSE.update, until=0.0, why="")
        a, notes = stuck_advisor(yolo=True), []
        reg = FakeRegistry(answer="error: DeepSeek API Error: Error code: 402 - {'error': {'message': 'Insufficient Balance'}}")
        self.assertIsNone(a.consult(reg, *a.stuck(), emit=notes.append))
        self.assertIn("paused for 60 min", notes[-1]["text"])
        self.assertTrue(A.paused())
        b = stuck_advisor(yolo=True)                              # a new request in the same daemon
        self.assertIsNone(b.stuck())
        self.assertIsNone(b.review_plan(reg, "1. x"))
        self.assertEqual(len(reg.calls), 1)                       # no second failing call
        A._PAUSE["until"] = 0.0                                   # an hour later
        self.assertIsNotNone(stuck_advisor(yolo=True).stuck())

    def test_an_outage_does_not_pause(self):
        A._PAUSE.update(until=0.0, why="")
        a = stuck_advisor(yolo=True)
        a.consult(FakeRegistry(answer="error: DeepSeek API Error: every model failed: deepseek-flash (503)"), *a.stuck())
        self.assertIsNone(A.paused())

    def test_no_deepseek_server(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        reg.catalog = {}
        self.assertIsNone(a.consult(reg, *a.stuck()))


def reply(content="", calls=None):
    return {"content": content, "reasoning": "", "tokens": 10, "prompt_tokens": 100,
            "finish_reason": "tool_calls" if calls else "stop", "tool_calls": calls or []}


def call(i, name, args):
    return [{"id": f"t{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]


class InTheLoop(Env):
    """Ray keeps hitting the same failing test: thinking goes to high first, then DeepSeek is asked once and its
    advice is in the messages for the next model call."""

    def test_stuck_agent_gets_advice(self):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir()
        n = 0
        seen_advice = []

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            if any(str(m.get("content", "")).startswith("[D.L. CLI] You were stuck") for m in messages):
                seen_advice.append(n)
                return reply("Fixed the expectation as advised.")
            return reply("", call(n, "run_command", {"CommandLine": f"node tetris.test.js # try {n}"}))

        reg = FakeRegistry()
        reg.route = lambda *a, **k: []
        reg.tick = lambda: None
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nfinish tetris"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "low", "effort_auto": True,
               "reasoning_budget_tokens": 1024, "user_text": "finish tetris", "mcp": reg}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "tool_run_command", return_value=FAIL), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=12, session_context=ctx)
        self.assertEqual(len(reg.calls), 1)
        self.assertEqual(ctx["effort"], "high")
        self.assertTrue(seen_advice)
        log = self.log()
        self.assertEqual(log[0]["result"], "ok")
        self.assertIn("outcome_of", log[-1])


PATCH = ("FILE: a.js\n<<<OLD\nlet x = 1;\n===\nlet x = 3;\nNEW>>>\n\n"
         "FILE: a.js\n<<<OLD\nlet y = 2;\n===\nlet y = 5;\nNEW>>>\n\n"
         "FILE: /etc/hosts\n<<<OLD\nlocalhost\n===\nx\nNEW>>>\n\n"
         "CHECK: node a.test.js prints 3\nWhy: x was never set.\n\n[model: deepseek-flash]")


class PatchMode(Env):
    """Stuck in known files: DeepSeek writes exact old -> new blocks; only blocks that match once reach Ray."""

    def ws(self):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir(exist_ok=True)
        (ws / "a.js").write_text("let x = 1;\nlet y = 2;\nlet y = 2;\n")
        return ws

    def test_only_unique_blocks_in_the_workspace_are_kept(self):
        valid, bad, check = A.parse_patch(PATCH, self.ws())
        self.assertEqual([(Path(b["file"]).name, b["new"]) for b in valid], [("a.js", "let x = 3;")])
        self.assertEqual(len(bad), 2)
        self.assertIn("found 2 times", bad[0])
        self.assertIn("not a file in the workspace", bad[1])
        self.assertEqual(check, "node a.test.js prints 3")

    def test_patch_note_has_the_blocks_and_the_check(self):
        ws = self.ws()
        a, reg = stuck_advisor(yolo=True, workspace=ws), FakeRegistry(answer=PATCH)
        note = a.patch(reg, *a.stuck(), files=a.target_files(["a.js"]))
        sent = reg.calls[0]
        self.assertEqual(sent["system"], A.PATCH_SYSTEM)
        self.assertIn("## File a.js", sent["prompt"])
        self.assertIn("let y = 2;", sent["prompt"])
        self.assertTrue(note.startswith("[D.L. CLI] You were stuck"))
        self.assertIn("<<<OLD\nlet x = 1;\n===\nlet x = 3;\nNEW>>>", note)
        self.assertIn("node a.test.js prints 3", note)
        self.assertIn("Dropped", note)
        self.assertNotIn("/etc/hosts\n<<<OLD", note)
        self.assertEqual(a.consults[-1]["patch_blocks"], 1)

    def test_a_long_patch_keeps_its_later_blocks(self):
        ws = self.ws()                                   # cut at 8,000 characters, the second block was lost
        long_new = "let x = 3; // " + "x" * 9000
        answer = (f"FILE: a.js\n<<<OLD\nlet x = 1;\n===\n{long_new}\nNEW>>>\n"
                  "FILE: a.js\n<<<OLD\nlet y = 2;\nlet y = 2;\n===\nlet y = 5;\nNEW>>>\nCHECK: node a.js\n\n"
                  "[model: deepseek-flash]")
        a, reg = stuck_advisor(yolo=True, workspace=ws), FakeRegistry(answer=answer)
        note = a.patch(reg, *a.stuck(), files=a.target_files(["a.js"]))
        self.assertEqual(a.consults[-1]["patch_blocks"], 2)
        self.assertIn("let y = 5;", note)

    def test_advice_that_starts_with_the_word_error_is_advice(self):
        answer = "Errors come from the test, not the code (401 is what it expects): fix line 3.\n\n[model: deepseek-flash]"
        a, reg = stuck_advisor(yolo=True), FakeRegistry(answer=answer)
        note = a.consult(reg, *a.stuck())
        self.assertIn("Errors come from the test", note or "")
        self.assertIsNone(A.paused())

    def test_a_patch_that_matches_nothing_becomes_advice(self):
        ws = self.ws()
        a = stuck_advisor(yolo=True, workspace=ws)
        reg = FakeRegistry(answer="FILE: a.js\n<<<OLD\nnot there\n===\nx\nNEW>>>\n\n[model: deepseek-flash]")
        note = a.patch(reg, *a.stuck(), files={"a.js": "let x = 1;"})
        self.assertTrue(note.startswith("[D.L. CLI] You were stuck"))
        self.assertIn("Its advice", note)

    def test_no_files_means_plain_advice(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        note = a.patch(reg, *a.stuck(), files={})
        self.assertEqual(reg.calls[0]["system"], A.SYSTEM)
        self.assertIn("Root cause", note)

    def test_oversized_files_fall_back_to_advice(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        note = a.patch(reg, *a.stuck(), files={"big.js": "x" * 70000})
        self.assertEqual(reg.calls[0]["system"], A.SYSTEM)
        self.assertNotIn("## File big.js", reg.calls[0]["prompt"])
        self.assertIn("Root cause", note)

    def test_target_files_are_the_ones_ray_works_on(self):
        ws = self.ws()
        (ws / "b.js").write_text("b")
        (ws / ".env").write_text("SECRET=1")
        a = A.Advisor({"workspace": ws})
        for _ in range(2):
            a.note_result("view_file", {"AbsolutePath": str(ws / "a.js")}, "1: let x")
        a.note_result("run_command", {"CommandLine": "node b.js && cat .env /tmp/x.js"}, "ok")
        self.assertEqual(list(a.target_files()), ["a.js", "b.js"])
        self.assertEqual(list(a.target_files(["b.js"])), ["b.js", "a.js"])

    def test_pro_gets_room_to_answer(self):
        a, reg = stuck_advisor(yolo=True), FakeRegistry()
        a.consult(reg, "why", "k1")
        a.consult(reg, "why", "k2", A.PRO)
        self.assertEqual([c["max_tokens"] for c in reg.calls], [16384, 32768])


class TextCalls(Env):
    def test_a_tool_call_written_as_text_is_not_a_loop(self):
        a = stuck_advisor(yolo=True)
        a.note_raise("tool call sent as text")
        a.note_raise("tool call sent as text")
        self.assertEqual(a.raises, [])


class TextCallRevive(Env):
    def test_a_text_call_to_a_stopped_server_turns_it_back_on(self):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir()
        reg = FakeRegistry()
        reg.route = lambda *a, **k: []
        reg.tick = lambda: None
        revived = []
        reg.revive = lambda name: revived.append(name) or True
        replies = iter([reply("<tool_call>\n<function=playwright__browser_navigate>\n<parameter=url>\nhttp://x\n"
                              "</parameter>\n</function>\n</tool_call>"), reply("Done.")])
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "open it"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": False, "effort": "low",
               "effort_auto": False, "user_text": "open it", "mcp": reg}
        with patch.object(cli, "chat_turn_in_context", side_effect=lambda *a, **k: next(replies)), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=5, session_context=ctx)
        self.assertEqual(revived, ["playwright__browser_navigate"])
        self.assertTrue(any("(playwright) had been turned off" in str(m.get("content", "")) for m in msgs))


class Watchdog(Env):
    """Coding work that goes 12 rounds without changing a project file is told to edit; at 18 DeepSeek writes the
    patch (or, with the helper off, Ray is told again)."""

    def run_reading(self, rounds=25, helper=True, answer=PATCH, failing=True):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir(exist_ok=True)
        (ws / "a.js").write_text("let x = 1;\nlet y = 2;\nlet y = 2;\n")
        n = 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            if any(str(m.get("content", "")).startswith(("[D.L. CLI] You were stuck", "[D.L. CLI] 18 rounds"))
                   for m in messages):
                return reply("Applied it.")
            name = "missing.js" if failing and n == 15 else "a.js"      # failing: one read fails after the nudge
            return reply("", call(n, "view_file", {"AbsolutePath": str(ws / name), "StartLine": n}))

        reg = FakeRegistry(answer=answer)
        reg.route = lambda *a, **k: []
        reg.tick = lambda: None
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nfix a.js"}]
        notes = []
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high", "effort_auto": False,
               "effort_reason": "coding task", "user_text": "fix a.js", "mcp": reg,
               "emit": lambda e: notes.append(e.get("text", "")) if e.get("type") == "notice" else None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0", "DL_ADVISOR": "1" if helper else "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=rounds, session_context=ctx)
        return reg, msgs, notes

    def test_nudge_at_12_then_patch_at_18(self):
        reg, msgs, notes = self.run_reading()
        texts = [str(m.get("content", "")) for m in msgs if m.get("role") == "user"]
        nudges = [t for t in texts if t.startswith("[D.L. CLI] 12 rounds without changing")]
        self.assertEqual(len(nudges), 1)
        self.assertEqual(len(reg.calls), 1)
        self.assertEqual(reg.calls[0]["system"], A.PATCH_SYSTEM)
        self.assertIn("## File a.js", reg.calls[0]["prompt"])
        self.assertTrue(any("<<<OLD\nlet x = 1;" in t for t in texts))
        self.assertTrue(any("Watchdog: 12 rounds" in t for t in notes))

    def test_no_patch_when_nothing_failed(self):
        """2026-11-15: quiet rounds of reading alone get the second note, not a DeepSeek patch."""
        reg, msgs, notes = self.run_reading(failing=False)
        texts = [str(m.get("content", "")) for m in msgs if m.get("role") == "user"]
        self.assertEqual(reg.calls, [])
        self.assertTrue(any(t.startswith("[D.L. CLI] 18 rounds and still no project file") for t in texts))
        with patch.dict(os.environ, {"DL_PATCH_NEEDS_FAILURE": "0"}):
            reg, _, _ = self.run_reading(failing=False)
        self.assertEqual(len(reg.calls), 1)

    def test_helper_off_tells_ray_again(self):
        reg, msgs, notes = self.run_reading(helper=False)
        texts = [str(m.get("content", "")) for m in msgs if m.get("role") == "user"]
        self.assertEqual(reg.calls, [])
        self.assertTrue(any(t.startswith("[D.L. CLI] 18 rounds and still no project file") for t in texts))

    def test_off_for_questions(self):
        ws = Path(self.tmp.name) / "ws2"
        ws.mkdir()
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "x"}]
        n = 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            return reply("", call(n, "view_file", {"AbsolutePath": str(ws / "x"), "StartLine": n}))
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": False, "effort": "medium",
               "effort_auto": True, "effort_reason": "explanation", "user_text": "explain x", "mcp": None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=20, session_context=ctx)
        self.assertFalse(any("rounds without changing" in str(m.get("content", "")) for m in msgs))


class WatchdogWithoutCheckpoints(Env):
    """Checkpoints that turned themselves off (no jj, too big a folder) report no change: the edit tools count then."""

    def test_edits_every_round_are_not_nudged(self):
        ws = Path(self.tmp.name) / "ws_off"
        ws.mkdir()
        (ws / "a.js").write_text("let x = 0;\n")
        n = 0

        class Off(cli.Checkpoints):
            def __init__(self, ws_, emit=None):
                super().__init__(ws_, emit)
                self.off = "jj is not installed"

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            if n > 14:
                return reply("Done.")
            return reply("", call(n, "write_to_file", {"TargetFile": str(ws / "a.js"), "CodeContent": f"let x = {n};\n",
                                                       "Overwrite": True}))
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nfix a.js"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high", "effort_auto": False,
               "effort_reason": "coding task", "user_text": "fix a.js", "mcp": None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "Checkpoints", Off), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "1", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0", "DL_ADVISOR": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=20, session_context=ctx)
        self.assertEqual((ws / "a.js").read_text(), "let x = 14;\n")
        self.assertFalse([m for m in msgs if "rounds without changing" in str(m.get("content", ""))])


class WatchdogIgnoresScratchFiles(Env):
    """Test, probe and scratch files are not a changed project file (the user's choice, 2026-11-15); the plan is."""

    def test_which_files_count(self):
        for name in ("tetris.test.js", "test_game.py", "game_test.go", "probe-tetris.html", "scratch.js", "tmp_gen.py",
                     "tests/unit/a.js", "/tmp/gen.js"):
            self.assertFalse(cli.project_change([name], Path(self.tmp.name)), name)
        for name in ("tetris.html", "src/game.js", "template.html", "contest.py", "latest.md", "PLAN.md"):
            self.assertTrue(cli.project_change([name], Path(self.tmp.name)), name)
        self.assertTrue(cli.project_change(["a.test.js", "a.js"]))

    def test_only_scratch_files_written_is_still_nudged(self):
        ws = Path(self.tmp.name) / "ws_scratch"
        ws.mkdir()
        (ws / "a.js").write_text("let x = 0;\n")
        n = 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            if n > 14:
                return reply("Done.")
            return reply("", call(n, "write_to_file", {"TargetFile": str(ws / f"probe_{n}.test.js"),
                                                       "CodeContent": f"// {n}\n", "Overwrite": True}))
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nfix a.js"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high", "effort_auto": False,
               "effort_reason": "coding task", "user_text": "fix a.js", "mcp": None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0", "DL_ADVISOR": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=20, session_context=ctx)
        self.assertEqual(len([m for m in msgs if str(m.get("content", "")).startswith("[D.L. CLI] 12 rounds")]), 1)


class LeanThinking(Env):
    """Auto effort on coding work: high in the first round and for 2 rounds after a failure, medium otherwise."""

    def test_high_to_plan_medium_to_act(self):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir()
        efforts, n = [], 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            efforts.append((k.get("effort"), k.get("budget")))
            if n >= 8:
                return reply("Done.")
            return reply("", call(n, "run_command", {"CommandLine": f"node t.js # {n}"}))

        def run(args, ws_):
            return ("Error: boom\n[Command exited with code 1]" if "# 3" in args.get("CommandLine", "")
                    else "ok\n[Command exited with code 0]")
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "x"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high",
               "effort_auto": True, "effort_reason": "coding task", "reasoning_budget_tokens": 4096,
               "user_text": "fix t.js", "mcp": None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "tool_run_command", side_effect=run), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0", "DL_ADVISOR": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=12, session_context=ctx)
        levels = [e for e, _ in efforts]
        self.assertEqual(levels[:6], ["high", "medium", "medium", "high", "high", "medium"])
        self.assertEqual(efforts[1][1], 2048)
        self.assertTrue(ctx.get("raised"))

    def test_a_long_failing_command_keeps_its_exit_code(self):
        ws = Path(self.tmp.name) / "ws_long"             # cut to its first 8,000 characters, the run looked like a pass
        ws.mkdir()
        efforts, n = [], 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            efforts.append(k.get("effort"))
            return reply("Done.") if n >= 3 else reply("", call(n, "run_command", {"CommandLine": f"node t.js # {n}"}))

        def run(args, ws_):
            return ("x" * 20000 + "\nFAIL t clears 4 rows\n[Command exited with code 1]"
                    if "# 1" in args.get("CommandLine", "") else "ok\n[Command exited with code 0]")
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "x"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high",
               "effort_auto": True, "effort_reason": "coding task", "reasoning_budget_tokens": 4096,
               "user_text": "fix t.js", "mcp": None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "tool_run_command", side_effect=run), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0", "DL_ADVISOR": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=5, session_context=ctx)
        first = next(str(m["content"]) for m in msgs if m.get("role") == "tool")
        self.assertIn("FAIL t clears 4 rows\n[Command exited with code 1]", first)
        self.assertLess(len(first), 8600)
        self.assertEqual(efforts, ["high", "high", "high"])

    def test_bare_filename_or_model2vec_reason_still_enables_lean_thinking(self):
        ws = Path(self.tmp.name) / "ws_bare"
        ws.mkdir()
        efforts, n = [], 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            efforts.append(k.get("effort"))
            return reply("Done.") if n >= 3 else reply("", call(n, "run_command", {"CommandLine": f"true # {n}"}))

        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "x"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high",
               "effort_auto": True, "effort_reason": "model2vec high", "reasoning_budget_tokens": 4096,
               "user_text": "change S to green and Z to red in tetris.html", "mcp": None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "tool_run_command", return_value="ok\n[Command exited with code 0]"), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0", "DL_ADVISOR": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=5, session_context=ctx)
        self.assertEqual(efforts, ["high", "medium", "medium"])



class Unavailable(Env):
    """A helper that cannot be reached is said out loud (2026-12-06: the server failed to start all day, silently)."""

    def test_a_server_that_does_not_start_gives_a_warning(self):
        reg = FakeRegistry()
        reg.enable = lambda name, why="": "error: deepseek did not start: the server stopped (exit code 1): SystemError"
        notes = []
        a = stuck_advisor()
        self.assertIsNone(a.consult(reg, "why", "k", emit=notes.append))
        self.assertEqual([n["level"] for n in notes], ["warn"])
        self.assertIn("DeepSeek helper unavailable: error: deepseek did not start", notes[0]["text"])
        self.assertIn("Ray goes on without it", notes[0]["text"])
        self.assertIn("did not start", self.log()[-1]["result"])

    def test_no_catalogue_entry_gives_a_warning(self):
        reg = FakeRegistry()
        reg.catalog = {}
        notes = []
        self.assertIsNone(stuck_advisor().consult(reg, "why", "k", emit=notes.append))
        self.assertIn("no deepseek server in the MCP catalogue", notes[0]["text"])


class Health(Env):
    def setUp(self):
        super().setUp()
        A.HEALTH.clear()
        A._HEALTH_WARNED.clear()
        self.addCleanup(A.HEALTH.clear)
        self.addCleanup(A._HEALTH_WARNED.clear)

    def cfg(self, out, code):
        script = Path(self.tmp.name) / "check.py"
        script.write_text(f"import os, sys\nprint({out!r} + os.environ.get('DEEPSEEK_API_KEY', '-'))\nsys.exit({code})\n")
        return {"command": sys.executable, "args": [str(script)], "env_inherit": ["PATH"],
                "env": {"DEEPSEEK_API_KEY": "k1"}}

    def test_check_notice_once_per_failure_and_status(self):
        self.assertEqual(A.status_line(), "on (not checked yet)")
        res = A.health_check(self.cfg("DeepSeek: ready, key ", 0))
        self.assertEqual((res["ok"], res["line"]), (True, "ready, key k1"))      # the entry's env reaches the check
        self.assertTrue(A.status_line().startswith("ready, key k1 (checked "))
        self.assertIsNone(A.health_notice("code"))
        res = A.health_check(self.cfg("DeepSeek: DeepSeek did not answer: Error code: 401 - ", 1))
        self.assertFalse(res["ok"])
        first = A.health_notice("code")
        self.assertIn("DeepSeek helper unavailable since", first)
        self.assertIn("Error code: 401", first)
        self.assertIsNone(A.health_notice("code"))                                # once per failure and session
        self.assertIsNotNone(A.health_notice("phone"))
        since = A.HEALTH["since"]
        A.health_check(self.cfg("DeepSeek: still down ", 1))
        self.assertEqual(A.HEALTH["since"], since)                                # the same failure goes on
        self.assertIsNone(A.health_notice("code"))
        self.assertTrue(A.status_line().startswith("unavailable since "))
        A.health_check(self.cfg("DeepSeek: ready ", 0))
        A.health_check(self.cfg("DeepSeek: down again ", 1))
        self.assertIsNotNone(A.health_notice("code"))                             # a new failure is told again

    def test_a_check_that_cannot_run(self):
        res = A.health_check({"command": "/nonexistent/python3", "args": ["x.py"], "env_inherit": ["PATH"], "env": {}})
        self.assertFalse(res["ok"])
        self.assertIn("did not run", res["line"])
        self.assertFalse(A.health_check(None)["ok"])

    def test_recheck_soon_after_a_failure(self):
        self.assertEqual(A.recheck_after(True, 0), 6 * 3600)
        self.assertEqual([A.recheck_after(False, n) for n in range(1, 8)], [60, 120, 240, 480, 960, 1800, 1800])

    def test_status_when_off(self):
        with patch.dict(os.environ, {"DL_ADVISOR": "0"}):
            self.assertEqual(A.status_line(), "off (DL_ADVISOR=0)")
            A.health_check(self.cfg("DeepSeek: down ", 1))
            self.assertIsNone(A.health_notice("code"))


class LoopGuardAsks(Env):
    """2026-12-06 19:35: the loop guard's retry skipped the round end, so thinking loops never reached the helper."""

    def test_two_thinking_loops_get_advice(self):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir()
        n = 0
        seen_advice = []

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            if any(str(m.get("content", "")).startswith("[D.L. CLI] You were stuck") for m in messages):
                seen_advice.append(n)
                return reply("Ran the test as advised.")
            return {**reply("thinking thinking"), "finish_reason": "loop", "loop_sentence": "Let me check again."}

        reg = FakeRegistry()
        reg.route = lambda *a, **k: []
        reg.tick = lambda: None
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nrun the key test"}]
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high", "effort_auto": False,
               "user_text": "run the key test", "mcp": reg}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=10, session_context=ctx)
        self.assertEqual(len(reg.calls), 1)
        self.assertIn("went in circles (thinking loop, thinking loop)", reg.calls[0]["prompt"])
        self.assertEqual(seen_advice, [3])


class StallAsks(Env):
    """The done check's "nothing changed" stop asks DeepSeek once first; nothing changed after the advice is the stop."""

    def setUp(self):
        super().setUp()
        p = patch.dict(A._PAUSE, {"until": 0, "why": ""})      # a 402 pauses the helper for the module's lifetime
        p.start()
        self.addCleanup(p.stop)

    def run_stall(self, answer):
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir()
        plan = ws / "PLAN.md"
        plan.write_text("# Plan\n\n## Progress\n\n- [x] write game.js\n- [ ] test the keys\n")
        reg = FakeRegistry(answer=answer)
        reg.route = lambda *a, **k: []
        reg.tick = lambda: None
        n = 0

        def turn(messages, *a, **k):
            nonlocal n
            n += 1
            return reply("I tested the keys.")

        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "[Now: x]\nexecute the plan"}]
        notes = []
        ctx = {"workspace": ws, "messages": msgs, "mode": "act", "yolo": True, "effort": "high", "effort_auto": False,
               "user_text": "execute the plan", "mcp": reg, "plan_file": str(plan),
               "emit": lambda e: notes.append(e.get("text", "")) if e.get("type") == "notice" else None}
        with patch.object(cli, "chat_turn_in_context", side_effect=turn), \
             patch.object(cli, "get_active_tools", return_value=[]), \
             patch.dict(os.environ, {"DL_REVIEW": "0", "DL_CHECKPOINTS": "0", "DL_BROWSER_CHECK": "0",
                                     "DL_EVIDENCE": "0"}):
            cli.execute_agent_loop(msgs, "http://127.0.0.1:1", "k", ws, max_turns=30, session_context=ctx)
        return n, reg, msgs, notes

    def test_one_consult_then_the_stop(self):
        n, reg, msgs, notes = self.run_stall("Run node keys.test.js; it was never run.\n\n[model: deepseek-flash]")
        self.assertEqual(len(reg.calls), 1)
        self.assertIn("test the keys", reg.calls[0]["prompt"])
        self.assertTrue(any(str(m.get("content", "")).startswith("[D.L. CLI] You were stuck") for m in msgs))
        self.assertEqual(sum(t.startswith("Stopped: PLAN.md has 1 open step") for t in notes), 1)
        self.assertEqual(n, 5)                         # 1 + 3 send-backs, the advice, then the stop

    def test_a_failed_consult_stops_as_before(self):
        n, reg, msgs, notes = self.run_stall("DeepSeek API Error: Error code: 402 - Insufficient Balance")
        self.assertEqual(len(reg.calls), 1)
        self.assertTrue(any(t.startswith("Stopped: PLAN.md") for t in notes))
        self.assertEqual(n, 4)

class TwoHelpers:
    """A registry with the antigravity built-in and the deepseek server (dl_mcp.McpRegistry's parts the helper uses)."""

    def __init__(self, ag="[model: gemini-4-hydrogen-low; 18 s]\n\nRoot cause: the score adds hard drops.",
                 ds="DeepSeek's advice\n\n[model: deepseek-flash]", catalog=("antigravity", "deepseek")):
        self.active, self.catalog, self.on = True, {n: object() for n in catalog}, set()
        self.answers = {"antigravity__ask_easy": ag, "antigravity__ask_hard": ag, A.TOOL: ds}
        self.calls, self.cards = [], []

    def owns(self, name):
        return name.split("__")[0] in self.on

    def enable(self, name, why=""):
        if name not in self.catalog:
            return f"error: no server {name}"
        self.on.add(name)
        return f"{name} is on"

    def leak(self, args):
        return None

    def approval(self, name, args):
        return (f"{name}(...)", "sends this text to " + ("Google's" if "antigravity" in name else "DeepSeek's")
                + " cloud", False)

    def call(self, name, args, mode="act", cancel=None):
        self.calls.append((name, args))
        return self.answers[name]


class AntigravityFirst(Env):
    """DL_ADVISOR_HELPER=antigravity: Hydrogen for the first consult, Neon for Pro-level ones, DeepSeek when it
    fails."""

    def setUp(self):
        super().setUp()
        p = patch.dict(os.environ, {"DL_ADVISOR_HELPER": "antigravity"})
        p.start()
        self.addCleanup(p.stop)
        for pause in (A._PAUSE, A._AG_PAUSE):
            pause.update(until=0.0, why="")
            self.addCleanup(pause.update, until=0.0, why="")

    def test_default_is_deepseek(self):
        with patch.dict(os.environ, {"DL_ADVISOR_HELPER": ""}):
            a, reg = stuck_advisor(yolo=True), TwoHelpers()
            a.consult(reg, *a.stuck())
        self.assertEqual([c[0] for c in reg.calls], [A.TOOL])

    def test_first_consult_asks_hydrogen_with_the_brief_and_the_rules(self):
        a, reg, notes = stuck_advisor(yolo=True), TwoHelpers(), []
        note = a.consult(reg, *a.stuck(), emit=notes.append)
        name, args = reg.calls[0]
        self.assertEqual(name, "antigravity__ask_easy")
        self.assertEqual(set(args), {"prompt", "instructions"})
        self.assertIn("## Task\nbuild tetris", args["prompt"])
        self.assertEqual(args["instructions"], A.SYSTEM)
        self.assertIn("a stronger model (Antigravity, gemini-4-hydrogen-low)", note)
        self.assertIn("Root cause: the score adds hard drops.", note)
        self.assertNotIn("[model:", note)
        self.assertTrue(notes[0]["text"].startswith("Asking Antigravity for help"))
        self.assertIn("Antigravity (gemini-4-hydrogen-low) answered", notes[-1]["text"])
        self.assertEqual((self.log()[0]["helper"], self.log()[0]["model"]), ("antigravity", "gemini-4-hydrogen-low"))

    def test_pro_level_consults_ask_neon(self):
        reg = TwoHelpers(ag="[model: gemini-4-neon-high; 22 s]\n\nThe plan misses the lock delay.")
        note = A.Advisor({"yolo": True, "user_text": "x"}).review_plan(reg, "1. build\n2. test")
        self.assertEqual(reg.calls[0][0], "antigravity__ask_hard")
        self.assertEqual(reg.calls[0][1]["instructions"], A.PLAN_SYSTEM)
        self.assertIn("a stronger model (Antigravity, gemini-4-neon-high) reviewed your plan", note)
        verdict, _ = A.Advisor({"yolo": True}).final_review(
            TwoHelpers(ag="[model: gemini-4-neon-high; 30 s]\n\nVERDICT: PASS"), "plan", "done", {"a.js": "x"}, 1)
        self.assertEqual(verdict, "pass")

    def test_a_failed_call_goes_to_deepseek(self):
        a, notes = stuck_advisor(yolo=True), []
        reg = TwoHelpers(ag="error: Error: the Antigravity CLI failed: print timeout after 300s")
        note = a.consult(reg, *a.stuck(), emit=notes.append)
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_easy", A.TOOL])
        self.assertIn("(DeepSeek, deepseek-flash)", note)
        self.assertTrue(any(n["text"].startswith("Antigravity helper failed: Error: the Antigravity CLI failed")
                            for n in notes))
        self.assertIn("antigravity: Error: the Antigravity CLI failed", self.log()[0]["fallback_from"])
        self.assertIsNone(A.ag_paused(), "a timeout does not pause Antigravity")

    def test_no_antigravity_entry_goes_to_deepseek(self):
        a, reg = stuck_advisor(yolo=True), TwoHelpers(catalog=("deepseek",))
        self.assertIn("(DeepSeek, deepseek-flash)", a.consult(reg, *a.stuck()))

    def test_signed_out_pauses_antigravity_and_deepseek_answers_meanwhile(self):
        a = stuck_advisor(yolo=True)
        reg = TwoHelpers(ag="error: Error: the Antigravity CLI is not signed in. Only the user can sign in")
        a.consult(reg, *a.stuck())
        self.assertTrue(A.ag_paused())
        b, reg2 = stuck_advisor(yolo=True), TwoHelpers()
        self.assertIn("(DeepSeek,", b.consult(reg2, *b.stuck()))
        self.assertEqual([c[0] for c in reg2.calls], [A.TOOL])
        self.assertTrue(A.status_line().startswith("Antigravity paused until "))

    def test_deepseek_paused_still_asks_antigravity(self):
        A._PAUSE.update(until=A.time.time() + 60, why="402 Insufficient Balance")
        self.assertTrue(A.enabled())
        a, reg = stuck_advisor(yolo=True), TwoHelpers()
        self.assertIn("(Antigravity,", a.consult(reg, *a.stuck()))
        A._AG_PAUSE.update(until=A.time.time() + 60, why="not signed in")
        self.assertFalse(A.enabled())

    def test_its_own_card_outside_yolo_and_a_no_is_not_retried_on_deepseek(self):
        a, reg, cards = stuck_advisor(), TwoHelpers(), []
        self.assertIsNone(a.consult(reg, *a.stuck(), approve=lambda k, s, r: cards.append((s, r)) or False))
        self.assertEqual(reg.calls, [])
        self.assertEqual(cards, [("antigravity__ask_easy(...)", "D.L. CLI's Antigravity helper: sends this text to "
                                                                "Google's cloud")])
        self.assertEqual(self.log()[0]["result"], "denied by the user")

    def test_a_patch_names_antigravity(self):
        with tempfile.TemporaryDirectory() as ws:
            Path(ws, "game.js").write_text("let score = 0;\nscore += drop * 2;\n")
            a = stuck_advisor(yolo=True, workspace=ws)
            ans = ("[model: gemini-4-hydrogen-low; 19 s]\n\nFILE: game.js\n<<<OLD\nscore += drop * 2;\n===\n"
                   "score += drop;\nNEW>>>\nCHECK: node game.test.js")
            notes = []
            note = a.patch(TwoHelpers(ag=ans), *a.stuck(), files={"game.js": "x"}, emit=notes.append)
        self.assertTrue(note.startswith("[D.L. CLI] You were stuck"), note)
        self.assertIn("(Antigravity, gemini-4-hydrogen-low) to write the fix", note)
        self.assertIn("Antigravity (gemini-4-hydrogen-low) wrote a patch", notes[-1]["text"])


class ThreeHelpers(TwoHelpers):
    """antigravity, claude and deepseek; answers per tool name."""

    def __init__(self, ag=None, cl=None, ds=None, catalog=("antigravity", "claude", "deepseek")):
        super().__init__(catalog=catalog)
        ag = ag or "[model: gemini-4-neon-high; 22 s]\n\nNeon's notes."
        cl = cl or "[model: claude-opus-5-5 high; 5 s]\n\nOpus's notes."
        self.answers = {"antigravity__ask_easy": ag, "antigravity__ask_hard": ag,
                        "claude__ask_easy": cl if isinstance(cl, list) else
                        cl.replace("claude-opus-5-5 high", "claude-sonnet-5-5 low"),
                        "claude__ask_hard": cl, A.TOOL: ds or "DeepSeek's advice\n\n[model: deepseek-v4-pro]"}

    def approval(self, name, args):
        return (f"{name}(...)", "sends this text off the PC", False)

    def call(self, name, args, mode="act", cancel=None):
        self.calls.append((name, args))
        a = self.answers[name]
        return a.pop(0) if isinstance(a, list) else a


class ClaudeInTheChain(Env):
    """DL_ADVISOR_HELPER=antigravity,claude,deepseek and DL_ADVISOR_AUDITOR=claude (the user's choice, 2026-12-08)."""

    def setUp(self):
        super().setUp()
        p = patch.dict(os.environ, {"DL_ADVISOR_HELPER": "antigravity,claude,deepseek", "DL_ADVISOR_AUDITOR": "claude"})
        p.start()
        self.addCleanup(p.stop)
        for pause in (A._PAUSE, *A._PAUSES.values()):
            pause.update(until=0.0, why="")
            self.addCleanup(pause.update, until=0.0, why="")

    def test_order_and_deepseek_always_last(self):
        self.assertEqual(A.helpers(), ["antigravity", "claude", "deepseek"])
        with patch.dict(os.environ, {"DL_ADVISOR_HELPER": "claude, nonsense antigravity"}):
            self.assertEqual(A.helpers(), ["claude", "antigravity", "deepseek"])
        with patch.dict(os.environ, {"DL_ADVISOR_HELPER": ""}):
            self.assertEqual(A.helpers(), ["deepseek"])

    def test_stuck_consult_goes_gemini_then_claude_then_deepseek(self):
        a, notes = stuck_advisor(yolo=True), []
        reg = ThreeHelpers(ag="error: Error: the Antigravity CLI failed: print timeout")
        note = a.consult(reg, *a.stuck(), emit=notes.append)
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_easy", "claude__ask_easy"])
        self.assertIn("(Claude, claude-sonnet-5-5 low)", note)
        self.assertTrue(any(n["text"].endswith("Asking Claude instead.") for n in notes))
        b = stuck_advisor(yolo=True)
        reg = ThreeHelpers(ag="error: Error: x", cl="error: Error: the Claude Code CLI failed: overloaded")
        note = b.consult(reg, *b.stuck())
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_easy", "claude__ask_easy", A.TOOL])
        self.assertIn("(DeepSeek,", note)
        self.assertIn("claude: Error: the Claude Code CLI failed", self.log()[-1]["fallback_from"])

    def test_claude_signed_out_is_paused_and_skipped(self):
        a = stuck_advisor(yolo=True)
        reg = ThreeHelpers(ag="error: Error: x", cl="error: Error: the Claude Code CLI is not signed in. Only the user")
        a.consult(reg, *a.stuck())
        self.assertTrue(A.builtin_paused("claude"))
        b, reg2 = stuck_advisor(yolo=True), ThreeHelpers(ag="error: Error: x")
        b.consult(reg2, *b.stuck())
        self.assertEqual([c[0] for c in reg2.calls], ["antigravity__ask_easy", A.TOOL])
        self.assertIn("Claude paused until", A.status_line())

    def test_a_refused_claude_card_asks_no_one_else(self):
        a, cards = stuck_advisor(), []
        reg = ThreeHelpers(ag="error: Error: x")
        approve = lambda k, s, r: cards.append(r) or ("Antigravity" in r)  # noqa: E731
        self.assertIsNone(a.consult(reg, *a.stuck(), approve=approve))
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_easy"])
        self.assertEqual(cards[-1], "D.L. CLI's Claude helper: sends this text off the PC")

    def test_plan_review_is_neon_then_an_opus_audit_in_one_note(self):
        reg = ThreeHelpers()
        note = A.Advisor({"yolo": True, "user_text": "build it"}).review_plan(reg, "1. build\n2. test")
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_hard", "claude__ask_hard"])
        audit = reg.calls[1][1]
        self.assertEqual(audit["instructions"], A.PLAN_AUDIT_SYSTEM)
        self.assertIn("## The first reviewer's notes (Antigravity, gemini-4-neon-high)\nNeon's notes.", audit["prompt"])
        self.assertIn("## The agent's plan\n1. build", audit["prompt"])
        self.assertTrue(note.startswith("[D.L. CLI] Before the user approves it, two stronger models reviewed your "
                                        "plan: Antigravity (gemini-4-neon-high) first, then Claude (claude-opus-5-5 "
                                        "high)"), note)
        self.assertIn("## Antigravity's notes\nNeon's notes.", note)
        self.assertIn("## Claude's audit\nOpus's notes.", note)

    def test_plan_audit_failing_leaves_the_first_review(self):
        reg = ThreeHelpers(cl="error: Error: x", ds="error: DeepSeek API Error: every model failed")
        note = A.Advisor({"yolo": True}).review_plan(reg, "1. x")
        self.assertIn("a stronger model (Antigravity, gemini-4-neon-high) reviewed your plan", note)

    def test_when_claude_did_the_first_review_deepseek_audits(self):
        reg = ThreeHelpers(ag="error: Error: x")
        note = A.Advisor({"yolo": True}).review_plan(reg, "1. x")
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_hard", "claude__ask_hard", A.TOOL])
        self.assertIn("## DeepSeek's audit", note)

    def test_without_an_auditor_one_review_as_before(self):
        with patch.dict(os.environ, {"DL_ADVISOR_AUDITOR": ""}):
            reg = ThreeHelpers()
            note = A.Advisor({"yolo": True}).review_plan(reg, "1. x")
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_hard"])
        self.assertIn("a stronger model (Antigravity, gemini-4-neon-high) reviewed your plan", note)

    def test_final_review_neon_until_it_passes_then_opus(self):
        adv = A.Advisor({"yolo": True, "user_text": "x"})
        reg = ThreeHelpers(ag=["[model: gemini-4-neon-high; 20 s]\n\nVERDICT: FIX\nMust fix:\n- a.js off by one",
                               "[model: gemini-4-neon-high; 20 s]\n\nVERDICT: PASS"],
                           cl=["[model: claude-opus-5-5 high; 6 s]\n\nVERDICT: FIX\nMust fix:\n- b.js never resets",
                               "[model: claude-opus-5-5 high; 6 s]\n\nVERDICT: PASS"])
        self.assertIn("Antigravity (Neon), then Claude (Opus) once it passes", adv.final_label())
        v, note = adv.final_review(reg, "plan", "done", {"a.js": "x"}, 1)
        self.assertEqual(v, "fix")
        self.assertIn("(Antigravity, gemini-4-neon-high, round 1 of at most 5)", note)
        notes = []
        v, note = adv.final_review(reg, "plan", "done", {"a.js": "x"}, 2, emit=notes.append)
        self.assertEqual(v, "fix")
        self.assertIn("(Claude, claude-opus-5-5 high, round 2 of at most 5)", note)
        self.assertIn("b.js never resets", note)
        self.assertTrue(any("Antigravity passed it in round 2; Claude audits it now." in n["text"] for n in notes))
        self.assertEqual(adv.final_label(), "Claude (Opus)")
        v, _ = adv.final_review(reg, "plan", "done", {"a.js": "x"}, 3)
        self.assertEqual(v, "pass")
        self.assertEqual([c[0] for c in reg.calls], ["antigravity__ask_hard", "antigravity__ask_hard",
                                                     "claude__ask_hard", "claude__ask_hard"])

    def test_final_audit_unreachable_after_a_pass_still_passes(self):
        reg = ThreeHelpers(ag="[model: gemini-4-neon-high; 20 s]\n\nVERDICT: PASS", cl="error: Error: x",
                           ds="error: DeepSeek API Error: every model failed")
        v, _ = A.Advisor({"yolo": True}).final_review(reg, "plan", "done", {"a.js": "x"}, 1)
        self.assertEqual(v, "pass")


if __name__ == "__main__":
    unittest.main()
