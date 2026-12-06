"""tools/test_dl_effort_sticky.py - a model whose profile keeps the top of its prompt stable (Qwen4-35B-A3B): DL_EFFORT_STICKY,
DL_EFFORT_OFF_AT_END, DL_MCP_IDLE_TURNS, DL_MCP_FIXED, DL_MCP_AUTO_ROUTE and DL_SYSTEM_PROMPT_FROZEN.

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


class OffAtEnd(unittest.TestCase):
    """DL_EFFORT_OFF_AT_END: thinking off is the prompt's end only; the level goes back down while the conversation is
    short (dl_effort.conversation_effort)."""
    ce = staticmethod(dl_effort.conversation_effort)

    def test_off_at_the_start_sends_the_start_level_off_at_the_end(self):
        msgs = [{"role": "user", "content": "good morning"}]
        self.assertEqual(self.ce(msgs, "none", 0), ("low", 0, True, False))
        self.assertEqual(msgs[-1][dl_effort.STICKY_MARK], "low")

    def test_off_later_keeps_the_conversations_level(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "user", "content": "thanks"}]
        self.assertEqual(self.ce(msgs, "none", 0, tokens=30000), ("high", 0, True, False))

    def test_a_higher_pick_steps_up(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "low"}, {"role": "user", "content": "b"}]
        self.assertEqual(self.ce(msgs, "high", 4096, tokens=30000), ("high", 4096, False, False))

    def test_a_lower_pick_goes_down_while_the_conversation_is_short(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "user", "content": "b"}]
        self.assertEqual(self.ce(msgs, "low", 1024, tokens=8191), ("low", 1024, False, False))
        self.assertEqual(msgs[-1][dl_effort.STICKY_MARK], "low")
        # and the next "off" follows the lowered level
        msgs.append({"role": "user", "content": "ok"})
        self.assertEqual(self.ce(msgs, "none", 0, tokens=8300), ("low", 0, True, False))

    def test_a_lower_pick_is_kept_higher_past_the_limit(self):
        msgs = [{"role": "user", "content": "a", "dl_effort_sent": "high"}, {"role": "user", "content": "b"}]
        self.assertEqual(self.ce(msgs, "low", 0, tokens=8192), ("high", dl_effort.budget_for("low"), False, True))

    def test_the_start_level_comes_from_the_profile(self):
        self.assertEqual(self.ce([{"role": "user", "content": "x"}], "none", 0, start="high"), ("high", 0, True, False))

    def test_the_servers_own_level_is_left_alone(self):
        msgs = [{"role": "user", "content": "a"}]
        self.assertEqual(self.ce(msgs, None, 0), (None, 0, False, False))
        self.assertNotIn(dl_effort.STICKY_MARK, msgs[-1])


class FrozenSystemPrompt(unittest.TestCase):
    """DL_SYSTEM_PROMPT_FROZEN: the system prompt stays byte for byte; memory changes go to the next user message."""
    MEM1 = "\n<project_memory>\n- [A](a.md)\n- [ ] step 1\n</project_memory>"
    MEM2 = "\n<project_memory>\n- [A](a.md)\n- [B](b.md)\n- [x] step 1\n</project_memory>"

    def prompt(self, mem, ws="/w"):
        return f"<identity>Ray in {ws}</identity>{mem}\n<rules>...</rules>"

    def test_a_memory_change_becomes_a_note_and_the_prompt_stays(self):
        msgs = [{"role": "system", "content": "old"}, {"role": "user", "content": "hi"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM1), self.MEM1, frozen=True)
        first = dict(msgs[0])
        self.assertEqual(first["content"], self.prompt(self.MEM1))
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "go on"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM2), self.MEM2, frozen=True)
        self.assertEqual(msgs[0]["content"], first["content"])                    # the same bytes
        note = msgs[-1]["content"]
        self.assertTrue(note.startswith("go on\n\n<memory_update>"))
        self.assertIn("now: - [B](b.md)", note)
        self.assertIn("gone: - [ ] step 1", note)
        self.assertIn("now: - [x] step 1", note)
        dl_cli.refresh_system(msgs, self.prompt(self.MEM2), self.MEM2, frozen=True)   # told once
        self.assertEqual(msgs[-1]["content"], note)
        # a later change still keeps the prompt, and says only what changed since the last note
        mem3 = self.MEM2.replace("- [B](b.md)\n", "")
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "next"}]
        dl_cli.refresh_system(msgs, self.prompt(mem3), mem3, frozen=True)
        self.assertEqual(msgs[0]["content"], first["content"])
        self.assertIn("gone: - [B](b.md)", msgs[-1]["content"])
        self.assertNotIn("step 1", msgs[-1]["content"])
        # and the memory going back to the frozen copy is a change as well
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "more"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM1), self.MEM1, frozen=True)
        self.assertEqual(msgs[0]["content"], first["content"])
        self.assertIn("now: - [ ] step 1", msgs[-1]["content"])

    def test_another_change_builds_it_again(self):
        msgs = [{"role": "system", "content": ""}, {"role": "user", "content": "hi"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM1), self.MEM1, frozen=True)
        dl_cli.refresh_system(msgs, self.prompt(self.MEM1, ws="/other"), self.MEM1, frozen=True)
        self.assertEqual(msgs[0]["content"], self.prompt(self.MEM1, ws="/other"))
        self.assertEqual(msgs[-1]["content"], "hi")

    def test_a_compaction_builds_it_again(self):
        msgs = [{"role": "system", "content": ""}, {"role": "user", "content": "hi"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM1), self.MEM1, frozen=True)
        dl_cli.refresh_system(msgs, self.prompt(self.MEM2), self.MEM2, frozen=True, force=True)
        self.assertEqual(msgs[0]["content"], self.prompt(self.MEM2))
        self.assertEqual(msgs[-1]["content"], "hi")

    def test_mid_turn_the_note_waits_for_the_next_user_message(self):
        msgs = [{"role": "system", "content": ""}, {"role": "user", "content": "hi"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM1), self.MEM1, frozen=True)
        msgs.append({"role": "tool", "content": "r"})
        dl_cli.refresh_system(msgs, self.prompt(self.MEM2), self.MEM2, frozen=True)
        self.assertEqual(msgs[0]["content"], self.prompt(self.MEM1))
        self.assertEqual(msgs[0]["dl_memory_seen"], self.MEM1)

    def test_not_frozen_it_is_built_each_time_without_marks(self):
        msgs = [{"role": "system", "content": "old", "dl_frozen": True}, {"role": "user", "content": "hi"}]
        dl_cli.refresh_system(msgs, self.prompt(self.MEM2), self.MEM2, frozen=False)
        self.assertEqual(msgs[0], {"role": "system", "content": self.prompt(self.MEM2)})

    def test_the_marks_are_not_sent(self):
        msgs = [{"role": "system", "content": "s", "dl_frozen": True, "dl_memory_seen": "m"}]
        sent = {}

        class Resp:
            def __enter__(self):
                return iter([b"data: [DONE]\n"])

            def __exit__(self, *a):
                return False

        def urlopen(req, *a, **k):
            sent.update(json.loads(req.data))
            return Resp()
        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                dl_cli.stream_chat_turn(msgs, "http://127.0.0.1:1", "", [])
            except Exception:  # noqa: BLE001 - only the request is checked here
                pass
        self.assertEqual(sent["messages"][0], {"role": "system", "content": "s"})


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
        (d / "off-at-end-model.json").write_text(json.dumps({"settings": {"DL_EFFORT_STICKY": 1,
                                                                          "DL_EFFORT_OFF_AT_END": 1}}))
        (d / "fixed-tools-model.json").write_text(json.dumps({"settings": {
            "DL_MCP_FIXED": "deepl, browser", "DL_MCP_AUTO_ROUTE": 0, "DL_MCP_IDLE_TURNS": 2}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DL_EFFORT_", "DL_MCP_"))}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        dl_profile.reset()
        self.addCleanup(dl_profile.reset)

    def send(self, messages, effort, budget, with_flag=False):
        sent, notes = [], []
        with mock.patch.object(dl_cli, "fit_context", return_value=False), \
                mock.patch.object(dl_cli, "stream_chat_turn",
                                  side_effect=lambda **k: sent.append((k["effort"], k["budget"]) + (
                                      (k.get("off_at_end", False),) if with_flag else ())) or {"ok": True}):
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

    def test_off_at_the_end_is_sent_with_the_conversations_level(self):
        dl_profile.use_model("off-at-end-model")
        msgs = [{"role": "user", "content": "explain", "dl_effort_sent": "high"}, {"role": "assistant", "content": "x"},
                {"role": "user", "content": "thanks"}]
        self.assertEqual(self.send(msgs, "none", 0, with_flag=True), (("high", 0, True), []))
        msgs = [{"role": "user", "content": "hello"}]
        self.assertEqual(self.send(msgs, "none", 0, with_flag=True), (("low", 0, True), []))

    def test_the_request_carries_the_flag(self):
        seen = {}

        class Resp:
            def __enter__(self):
                return iter([b"data: [DONE]\n"])

            def __exit__(self, *a):
                return False

        def urlopen(req, *a, **k):
            seen.update(json.loads(req.data))
            return Resp()
        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                dl_cli.stream_chat_turn([{"role": "user", "content": "hi"}], "http://127.0.0.1:1", "", [],
                                        effort="high", off_at_end=True)
            except Exception:  # noqa: BLE001 - only the request is checked here
                pass
        self.assertEqual(seen.get("reasoning_effort"), "high")
        self.assertEqual(seen.get("chat_template_kwargs"), {"thinking_off_at_end": True})

    def test_the_in_session_handoff_keeps_the_level(self):
        import dl_handoff
        dl_profile.use_model("off-at-end-model")
        sent = []
        msgs = [{"role": "user", "content": "build it", "dl_effort_sent": "high"},
                {"role": "assistant", "content": "done " * 6000}]       # past DL_EFFORT_DOWN_MAX_TOKENS
        with mock.patch.object(dl_cli, "stream_chat_turn",
                               side_effect=lambda *a, **k: sent.append((k["effort"], k["budget"])) or {"content": ""}), \
                mock.patch.dict(os.environ, {"DL_HANDOFF_LLM": "1"}):
            dl_handoff.in_session_handoff_diary(msgs, [], Path("."), "http://127.0.0.1:1", "")
        self.assertEqual(sent[0][0], "high")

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

    def test_the_fixed_set_is_on_from_the_start_in_its_order_and_stays(self):
        import copy
        from test_dl_mcp import CATALOG
        dl_profile.use_model("fixed-tools-model")
        cat = copy.deepcopy(CATALOG)
        cat["settings"]["max_tools"] = 10                                # the set fits the limit
        r = registry(catalog=cat)
        try:
            self.assertEqual(r.route("hello"), [])
            self.assertEqual(list(r.enabled), ["fetch", "deepl", "browser"])
            first = [t["function"]["name"] for t in r.tools()]
            for text in ("something else", "and more", "and more again"):
                r.tick()
                r.route(text)
            r.tick()
            self.assertEqual([t["function"]["name"] for t in r.tools()], first)    # never idled (idle turns 2)
        finally:
            r.close()

    def test_a_server_over_the_limit_never_pushes_the_fixed_set_out(self):
        dl_profile.use_model("fixed-tools-model")
        r = registry()                                                  # 5 tools at most; the set alone has 5
        try:
            r.route("hello")
            r.enable("google", "asked")                                 # 2 more: fetch (default) goes, the set stays
            self.assertEqual(set(r.enabled), {"deepl", "browser", "google"})
        finally:
            r.close()

    def test_words_no_longer_turn_servers_on(self):
        dl_profile.use_model("fixed-tools-model")
        r = registry()
        try:
            self.assertEqual(r.route("send an e-mail"), [])
            self.assertNotIn("google", r.enabled)
            self.assertTrue(r.enable("google", "asked").startswith("google is on"))   # the model's mcp tool still can
        finally:
            r.close()

    def test_a_prompts_origin_still_turns_its_server_on(self):
        import copy
        from test_dl_mcp import CATALOG
        dl_profile.use_model("fixed-tools-model")
        cat = copy.deepcopy(CATALOG)
        cat["servers"]["google"]["origins"] = ["ray-android"]
        r = registry(catalog=cat)
        try:
            self.assertEqual(r.route("what's up", origin="ray-android"), [("google", "ray-android")])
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


class ContextTarget(unittest.TestCase):
    """DL_CONTEXT_TARGET (2026-12-06): with Qwen4's 131,072-token context a compaction or handoff keeps at most this many
    tokens instead of 60% of the limit, so the first turn after it is quick to read again."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for mod in {dl_profile, dl_cli.dl_profile}:
            p = mock.patch.object(mod, "profiles_dir", lambda d=d: d)
            p.start()
            self.addCleanup(p.stop)
        (d / "big-context-model.json").write_text(json.dumps({"settings": {"DL_CONTEXT_TARGET": 40000}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith("DL_CONTEXT_")}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        dl_profile.reset()
        self.addCleanup(dl_profile.reset)

    def target(self, ctx):
        import dl_context
        seen = []
        with mock.patch.object(dl_cli, "context_window", return_value=ctx), \
                mock.patch.object(dl_context, "compact_history", side_effect=lambda m, t, limit, target, **k: seen.append((limit, target))):
            dl_context.fit_context([{"role": "user", "content": "hi"}], [], "http://127.0.0.1:1", "")
        return seen[0]

    def test_the_profile_caps_what_a_compaction_keeps(self):
        dl_profile.use_model("big-context-model")
        self.assertEqual(self.target(131072), (115072, 40000))
        self.assertEqual(self.target(65536), (49536, 29721))          # under the cap: 60% of the limit as before

    def test_without_the_setting_it_is_60_percent_of_the_limit(self):
        dl_profile.use_model("another-model")
        self.assertEqual(self.target(131072), (115072, 69043))
