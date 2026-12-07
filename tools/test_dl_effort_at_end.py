"""tools/test_dl_effort_at_end.py - DL_EFFORT_AT_END (Qwen4, 2026-12-07): every request sends the same level for the
prompt's first sentence, and a turn that wants another level gets the template's own sentence at the end of its
newest user or tool message, so the cached prompt stays a prefix of the next one.  No model, no network.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_effort_at_end.py
"""
from __future__ import annotations

import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dl_effort as E  # noqa: E402


def convo(text="fix the bug"):
    return [{"role": "system", "content": "s"}, {"role": "user", "content": text}]


class NotedEffort(unittest.TestCase):
    def test_the_header_level_is_always_the_start(self):
        for want in ("low", "medium", "high", "xhigh"):
            level, budget, off, kept = E.noted_effort(convo(), want, 0, start="low")
            self.assertEqual((level, off, kept), ("low", False, False))
            self.assertGreater(budget, 0)

    def test_the_start_level_needs_no_note(self):
        msgs = convo()
        E.noted_effort(msgs, "low", 0, start="low")
        self.assertEqual(msgs[-1]["content"], "fix the bug")

    def test_a_raise_is_a_note_once(self):
        msgs = convo()
        E.noted_effort(msgs, "high", 0, start="low")
        self.assertEqual(msgs[-1]["content"], "fix the bug\n\nReasoning effort is set to high.")
        E.noted_effort(msgs, "high", 0, start="low")                     # a retry of the same request
        self.assertEqual(msgs[-1]["content"].count("Reasoning effort"), 1)
        msgs += [{"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
                 {"role": "tool", "tool_call_id": "1", "content": "ok"}]
        E.noted_effort(msgs, "medium", 0, start="low")                   # medium is high's sentence on Qwen4
        self.assertEqual(msgs[-1]["content"], "ok")

    def test_going_down_is_a_note_too(self):
        msgs = convo()
        E.noted_effort(msgs, "high", 0, start="low")
        msgs += [{"role": "assistant", "content": "done"}, {"role": "user", "content": "thanks, and the time?"}]
        level, _b, _off, kept = E.noted_effort(msgs, "low", 0, start="low")
        self.assertEqual((level, kept), ("low", False))
        self.assertTrue(msgs[-1]["content"].endswith("Reasoning effort is set to low."))

    def test_qwen4s_profile_header_high_and_a_low_note(self):
        """The live profile's choice (DL_EFFORT_START high): high needs no note, low is a note."""
        msgs = convo("what time is it?")
        level, *_ = E.noted_effort(msgs, "low", 0, start="high")
        self.assertEqual(level, "high")
        self.assertTrue(msgs[-1]["content"].endswith("Reasoning effort is set to low."))
        msgs += [{"role": "assistant", "content": "noon"}, {"role": "user", "content": "fix the parser"}]
        E.noted_effort(msgs, "medium", 0, start="high")
        self.assertTrue(msgs[-1]["content"].endswith("Reasoning effort is set to high."))   # back up from the note's low

    def test_off_stays_at_the_end(self):
        msgs = convo("hi")
        level, budget, off, _k = E.noted_effort(msgs, "none", 2048, start="low")
        self.assertEqual((level, budget, off), ("low", 0, True))
        self.assertEqual(msgs[-1]["content"], "hi")

    def test_a_list_content_gets_a_text_part(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": [{"type": "text", "text": "look"}]}]
        E.noted_effort(msgs, "xhigh", 0, start="low")
        self.assertEqual(msgs[-1]["content"][-1], {"type": "text", "text": "Reasoning effort is set to xhigh."})

    def test_no_level_is_left_alone(self):
        msgs = convo()
        self.assertEqual(E.noted_effort(msgs, None, 0, start="low"), (None, 0, False, False))
        self.assertEqual(msgs[-1]["content"], "fix the bug")


class PrefixWithTheRealTemplate(unittest.TestCase):
    """On the vendored Qwen4 template: a conversation at low that turns to high keeps its earlier prompt as an exact
    prefix (the note is at the end), and two conversations at different levels share their system block."""

    @classmethod
    def setUpClass(cls):
        root = HERE.parent
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from serve import frontend as FE
        from serve import server
        cls.FE, cls.server = FE, server
        cls.ct = FE.ChatTemplate(root / "tests" / "data" / "qwen4" / "chat_template.jinja")

    def setUp(self):
        self.FE.use_family("qwen4")
        self.addCleanup(self.FE.use_family, None)

    def prompt(self, msgs, level):
        req = {"model": "m", "reasoning_effort": level,
               "messages": [{k: v for k, v in m.items() if not k.startswith("dl_")} for m in msgs]}
        messages, tools, kw = self.FE.openai_to_messages(req)
        svc = object.__new__(self.server.Service)
        svc.hy4, svc.template, svc.stop_ids, svc.family = False, self.ct, set(), "qwen4"
        return svc.render_prompt(messages, tools, kw)

    def test_a_raise_keeps_the_prefix(self):
        msgs = convo("what time is it?")
        level, *_ = E.noted_effort(msgs, "low", 0, start="low")
        first = self.prompt(msgs, level)
        msgs += [{"role": "assistant", "content": "It is noon."}, {"role": "user", "content": "now fix the parser"}]
        level, *_ = E.noted_effort(msgs, "high", 0, start="low")
        second = self.prompt(msgs, level)
        self.assertTrue(second.startswith(first.rsplit("<|im_start|>assistant", 1)[0]))
        self.assertIn("Reasoning effort is set to high.", second.rsplit("<|im_start|>system", 1)[-1])
        self.assertTrue(second.startswith("<|im_start|>system\nReasoning effort is set to low."))

    def test_conversations_at_different_levels_share_the_system_block(self):
        a, b = convo("hi"), convo("refactor the module")
        la, *_ = E.noted_effort(a, "low", 0, start="low")
        lb, *_ = E.noted_effort(b, "xhigh", 0, start="low")
        pa, pb = self.prompt(a, la), self.prompt(b, lb)
        self.assertEqual(pa.split("<|im_end|>")[0], pb.split("<|im_end|>")[0])


def tool(name):
    return {"type": "function", "function": {"name": name, "description": "does a thing",
                                             "parameters": {"type": "object", "properties": {}}}}


class Retries(unittest.TestCase):
    """The Antigravity audit of 2026-12-07: the in-session handoff's prompt stayed in the conversation once a level
    note changed its text (C3b-1); the overflow retry built a compaction's new header from the tools shown before, servers
    gone off included (NC7), and sent no level note when the compaction archived the message that stated it (C3c-2)."""

    def setUp(self):
        import json
        import os
        import tempfile
        from unittest import mock
        import dl_cli
        import dl_profile
        self.cli, self.mock = dl_cli, mock
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for mod in {dl_profile, dl_cli.dl_profile}:
            p = mock.patch.object(mod, "profiles_dir", lambda d=d: d)
            p.start()
            self.addCleanup(p.stop)
        (d / "q4.json").write_text(json.dumps({"settings": {"DL_TOOLS_AT_END": 1, "DL_EFFORT_AT_END": 1,
                                                           "DL_EFFORT_START": "high", "DL_EFFORT_STICKY": 1}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DL_EFFORT_", "DL_MCP_", "DL_TOOLS_", "DL_HANDOFF"))}
        env["DL_HANDOFF_LLM"] = "1"
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        dl_profile.reset()
        self.addCleanup(dl_profile.reset)
        dl_profile.use_model("q4")

    def test_the_handoff_prompt_leaves_with_its_level_note(self):
        import dl_handoff
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "build it"},
                {"role": "assistant", "content": "done"}]
        before = [dict(m) for m in msgs]
        sent = []
        with self.mock.patch.object(self.cli, "stream_chat_turn",
                                    side_effect=lambda m, *a, **k: sent.append((dict(m[-1]), k["effort"])) or {"content": ""}):
            dl_handoff.in_session_handoff_diary(msgs, [], Path("."), "http://127.0.0.1:1", "")
        self.assertEqual(sent[0][1], "high")                                        # the header's level
        self.assertTrue(sent[0][0]["content"].endswith("Reasoning effort is set to low."))   # the handoff's, as a note
        self.assertEqual(msgs, before)                                              # nothing left behind

    def test_the_overflow_retry_builds_the_header_from_the_tools_on_now_and_states_the_level(self):
        core, music = [tool("run_command"), tool("mcp")], tool("pc_music__play")
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "play"}]
        with self.mock.patch.object(self.cli, "fit_context", return_value=False), \
                self.mock.patch.object(self.cli, "stream_chat_turn", return_value={"ok": True}):
            self.cli.chat_turn_in_context(msgs, "u", "", core)                      # the header: core
            msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "louder"}]
            self.cli.chat_turn_in_context(msgs, "u", "", [*core, music])            # music shown at the end
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "the time, briefly"}]

        def compact(m):                     # a compaction: a new system prompt, the turns before archived
            m[:] = [{"role": "system", "content": "s2", "dl_frozen": True}, {"role": "user", "content": "the time, briefly"}]
        calls = []

        def stream(**k):
            calls.append((k["prompt_tools"], [t["function"]["name"] for t in k["tools"]], k["messages"][-1]["content"]))
            if len(calls) == 1:
                raise RuntimeError("exceeds the context window: prompt (140000 tokens)")
            return {"ok": True}
        with self.mock.patch.object(self.cli, "fit_context", side_effect=[False, True]), \
                self.mock.patch.object(self.cli, "stream_chat_turn", side_effect=stream):
            self.cli.chat_turn_in_context(msgs, "u", "", core, effort="low", on_compact=compact)   # music went off
        self.assertTrue(calls[0][2].endswith("Reasoning effort is set to low."))
        self.assertEqual(calls[1][0], ["run_command", "mcp"])                      # not the music server gone off
        self.assertEqual(calls[1][1], ["run_command", "mcp"])
        self.assertTrue(calls[1][2].endswith("Reasoning effort is set to low."))   # stated again after the compaction
        self.assertEqual(calls[1][2].count("Reasoning effort"), 1)


if __name__ == "__main__":
    unittest.main()
