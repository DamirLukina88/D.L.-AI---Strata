"""tools/test_dl_tools_at_end.py - DL_TOOLS_AT_END (Qwen4, 2026-12-07): the tools a conversation started with stay the
prompt's header; a tool turned on later is shown once at the prompt's end and declared from then on, so the cached
prompt stays a prefix of the next one.  On 12-06/07 a tool list that changed read the whole conversation again 14
times (173K tokens).  No model, no network.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_tools_at_end.py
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
import dl_mcp  # noqa: E402
import dl_profile  # noqa: E402
import dl_prompt as P  # noqa: E402


def tool(name, desc="does a thing"):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}}}


CORE = [tool("run_command"), tool("mcp"), tool("weather__get")]
MUSIC = tool("pc_music__pc_play_music", "Play music on the PC.")


def names(tools):
    return [t["function"]["name"] for t in tools]


class ConversationTools(unittest.TestCase):
    def convo(self):
        return [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "play music"}]

    def test_the_first_call_keeps_its_tools_as_the_header(self):
        msgs = self.convo()
        sent, header = P.conversation_tools(msgs, CORE)
        self.assertEqual((names(sent), header), (names(CORE), names(CORE)))
        self.assertEqual(msgs[0][P.TOOLS_HEAD], CORE)
        self.assertEqual(msgs[1]["content"], "play music")              # nothing new: no note

    def test_a_tool_turned_on_later_is_shown_once_on_the_newest_message(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs += [{"role": "assistant", "content": "", "tool_calls": [{"id": "1", "function": {"name": "mcp"}}]},
                 {"role": "tool", "tool_call_id": "1", "content": "pc_music is on."}]
        sent, header = P.conversation_tools(msgs, [*CORE, MUSIC])
        self.assertEqual(header, names(CORE))                           # the header did not change
        self.assertEqual(names(sent), [*names(CORE), "pc_music__pc_play_music"])
        note = msgs[-1]["content"]
        self.assertTrue(note.startswith("pc_music is on.\n\n<new_tools>\n"))
        self.assertIn(json.dumps(MUSIC, ensure_ascii=False), note)
        self.assertEqual(msgs[1]["content"], "play music")              # earlier messages are never touched
        again = P.conversation_tools(msgs, [*CORE, MUSIC])              # a retry of the same call
        self.assertEqual(msgs[-1]["content"], note)
        self.assertEqual(again, (sent, header))

    def test_a_tool_that_cannot_be_placed_waits_for_the_next_call(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs.append({"role": "assistant", "content": "thinking..."})
        sent, _ = P.conversation_tools(msgs, [*CORE, MUSIC])
        self.assertEqual(names(sent), names(CORE))                      # not shown yet: not declared yet
        self.assertNotIn("<new_tools>", msgs[-1]["content"])
        msgs.append({"role": "user", "content": "go on"})
        sent, _ = P.conversation_tools(msgs, [*CORE, MUSIC])
        self.assertIn("pc_music__pc_play_music", names(sent))
        self.assertIn("<new_tools>", msgs[-1]["content"])

    def test_a_changed_definition_is_shown_again(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs.append({"role": "user", "content": "a"})
        P.conversation_tools(msgs, [*CORE, MUSIC])
        changed = tool("pc_music__pc_play_music", "Play music on the PC speakers.")
        msgs.append({"role": "user", "content": "b"})
        sent, _ = P.conversation_tools(msgs, [*CORE, changed])
        self.assertIn("PC speakers", msgs[-1]["content"])
        self.assertEqual(sent[-1], changed)
        self.assertEqual(names(sent).count("pc_music__pc_play_music"), 1)

    def test_a_shown_tool_stays_declared_after_its_server_goes_off(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs.append({"role": "user", "content": "a"})
        P.conversation_tools(msgs, [*CORE, MUSIC])
        msgs.append({"role": "user", "content": "b"})
        sent, header = P.conversation_tools(msgs, CORE)                 # pc_music went off
        self.assertEqual(names(sent), [*names(CORE), "pc_music__pc_play_music"])
        self.assertEqual(header, names(CORE))

    def test_a_header_tool_whose_server_went_off_stays_in_the_header(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs.append({"role": "user", "content": "a"})
        sent, header = P.conversation_tools(msgs, CORE[:2])
        self.assertEqual((names(sent), header), (names(CORE), names(CORE)))

    def test_a_rebuilt_system_prompt_starts_a_new_header(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs.append({"role": "user", "content": "a"})
        P.conversation_tools(msgs, [*CORE, MUSIC])
        msgs[0] = {"role": "system", "content": "s2", "dl_frozen": True}  # mode switch / compaction / handoff
        sent, header = P.conversation_tools(msgs, [*CORE, MUSIC])
        self.assertEqual(header, [*names(CORE), "pc_music__pc_play_music"])
        self.assertEqual(msgs[0][P.TOOLS_LATE], {})

    def test_the_header_survives_a_frozen_refresh(self):
        msgs = [{"role": "system", "content": "base <m>old</m>", "dl_frozen": True, "dl_memory_seen": "<m>old</m>",
                 "dl_memory_frozen": "<m>old</m>"}, {"role": "user", "content": "hi"}]
        P.conversation_tools(msgs, CORE)
        P.refresh_system(msgs, "base <m>new</m>", "<m>new</m>", frozen=True)   # only the memory changed: a note
        self.assertEqual(msgs[0][P.TOOLS_HEAD], CORE)
        P.refresh_system(msgs, "other base", "", frozen=True)                   # anything else: built again
        self.assertNotIn(P.TOOLS_HEAD, msgs[0])

    def test_a_list_content_gets_a_text_part(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE)
        msgs.append({"role": "user", "content": [{"type": "text", "text": "look"}]})
        P.conversation_tools(msgs, [*CORE, MUSIC])
        self.assertEqual(msgs[-1]["content"][0], {"type": "text", "text": "look"})
        self.assertTrue(msgs[-1]["content"][1]["text"].startswith("<new_tools>"))

    def test_no_system_prompt_sends_the_tools_as_they_are(self):
        msgs = [{"role": "user", "content": "hi"}]
        self.assertEqual(P.conversation_tools(msgs, CORE), (CORE, None))


class Requests(unittest.TestCase):
    """chat_turn_in_context under a profile with and without DL_TOOLS_AT_END."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for mod in {dl_profile, dl_mcp.dl_profile, dl_cli.dl_profile}:
            p = mock.patch.object(mod, "profiles_dir", lambda d=d: d)
            p.start()
            self.addCleanup(p.stop)
        (d / "at-end-model.json").write_text(json.dumps({"settings": {"DL_TOOLS_AT_END": 1}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DL_EFFORT_", "DL_MCP_", "DL_TOOLS_"))}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        dl_profile.reset()
        self.addCleanup(dl_profile.reset)

    def send(self, messages, tools):
        sent = []
        with mock.patch.object(dl_cli, "fit_context", return_value=False), \
                mock.patch.object(dl_cli, "stream_chat_turn", side_effect=lambda **k: sent.append(k) or {"ok": True}):
            dl_cli.chat_turn_in_context(messages, "http://127.0.0.1:1", "", tools)
        return sent[0]

    def test_the_profile_sends_the_header_names(self):
        dl_profile.use_model("at-end-model")
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "hi"}]
        k = self.send(msgs, CORE)
        self.assertEqual((names(k["tools"]), k["prompt_tools"]), (names(CORE), names(CORE)))
        msgs.append({"role": "user", "content": "play"})
        k = self.send(msgs, [*CORE, MUSIC])
        self.assertEqual(k["prompt_tools"], names(CORE))
        self.assertIn("pc_music__pc_play_music", names(k["tools"]))
        self.assertIn("<new_tools>", msgs[-1]["content"])

    def test_other_models_send_the_tools_as_before(self):
        dl_profile.use_model("another-model")
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "hi"}]
        k = self.send(msgs, [*CORE, MUSIC])
        self.assertEqual((k["tools"], k["prompt_tools"]), ([*CORE, MUSIC], None))
        self.assertNotIn(P.TOOLS_HEAD, msgs[0])

    def test_the_request_carries_both_template_flags(self):
        seen = {}

        class Resp:
            def __enter__(self):
                return iter([b"data: [DONE]\n"])

            def __exit__(self, *a):
                return False

        def urlopen(req, *a, **k):
            seen.update(json.loads(req.data))
            return Resp()
        msgs = [{"role": "system", "content": "s", P.TOOLS_HEAD: CORE, P.TOOLS_LATE: {}}, {"role": "user", "content": "hi"}]
        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                dl_cli.stream_chat_turn(msgs, "http://127.0.0.1:1", "", CORE, effort="high", off_at_end=True,
                                        prompt_tools=["run_command"])
            except Exception:  # noqa: BLE001 - only the request is checked here
                pass
        self.assertEqual(seen.get("chat_template_kwargs"), {"thinking_off_at_end": True, "prompt_tools": ["run_command"]})
        self.assertEqual(seen["messages"][0], {"role": "system", "content": "s"})      # the dl_ keys are never sent


class PrefixWithTheRealTemplate(unittest.TestCase):
    """Ray's side and the server's together, on the vendored Qwen4 template: the prompt before a server came on is an
    exact prefix of the prompt after it (the engine reuses it), and without DL_TOOLS_AT_END it is not."""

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

    def prompt(self, msgs, tools, header):
        req = {"model": "m", "reasoning_effort": "high", "tools": tools,
               "messages": [{k: v for k, v in m.items() if not k.startswith("dl_")} for m in msgs]}
        if header is not None:
            req["chat_template_kwargs"] = {"prompt_tools": header}
        messages, tools, kw = self.FE.openai_to_messages(req)
        svc = object.__new__(self.server.Service)
        svc.hy4, svc.template, svc.stop_ids, svc.family = False, self.ct, set(), "qwen4"
        return svc.render_prompt(messages, tools, kw)

    def turns(self, at_end):
        msgs = [{"role": "system", "content": "You are Ray.", "dl_frozen": True},
                {"role": "user", "content": "play my liked songs on the PC"}]
        tools, header = P.conversation_tools(msgs, CORE) if at_end else (CORE, None)
        first = self.prompt(msgs, tools, header)
        msgs += [{"role": "assistant", "content": "", "reasoning_content": "Turn on pc_music.",
                  "tool_calls": [{"id": "c1", "type": "function",
                                  "function": {"name": "mcp", "arguments": {"action": "enable", "server": "pc_music"}}}]},
                 {"role": "tool", "tool_call_id": "c1", "content": "pc_music is on."}]
        active = [*CORE, MUSIC]
        tools, header = P.conversation_tools(msgs, active) if at_end else (active, None)
        return first, self.prompt(msgs, tools, header)

    def test_the_earlier_prompt_stays_a_prefix(self):
        first, second = self.turns(at_end=True)
        self.assertTrue(second.startswith(first), "the prompt changed before its end")
        self.assertIn("<new_tools>", second[len(first):])
        self.assertIn('"name": "pc_music__pc_play_music"', second[len(first):])
        self.assertNotIn("pc_music__pc_play_music", second.split("<|im_end|>")[0])     # not in the header

    def test_without_the_setting_the_header_changes(self):
        first, second = self.turns(at_end=False)
        self.assertFalse(second.startswith(first))                  # today's behaviour: the whole prompt is read again


class PrefixWithTheCoderTemplate(PrefixWithTheRealTemplate):
    """The same on the coder's template (Qwen3.8-Flash-Next IQ1_M, the Qwen form: family None, 2026-12-07), at the
    default effort and at a low one with #458's effort at the end: there the engine checkpoints in front of the
    effort's trailing system turn, so the prompt up to that turn is what must stay a prefix."""

    effort, effort_end = "high", False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ct = cls.FE.ChatTemplate(HERE.parent / "tests" / "data" / "qwen3next-coder" / "chat_template.jinja")

    def setUp(self):
        self.FE.use_family(None)
        self.addCleanup(self.FE.use_family, None)

    def prompt(self, msgs, tools, header):
        req = {"model": "m", "reasoning_effort": self.effort, "tools": tools,
               "messages": [{k: v for k, v in m.items() if not k.startswith("dl_")} for m in msgs]}
        if header is not None:
            req["chat_template_kwargs"] = {"prompt_tools": header}
        messages, tools, kw = self.FE.openai_to_messages(req)
        svc = object.__new__(self.server.Service)
        svc.hy4, svc.inkling, svc.template, svc.stop_ids, svc.family = False, False, self.ct, set(), None
        svc.effort_end = self.effort_end
        return svc.render_prompt(messages, tools, kw)

    def turns(self, at_end):
        first, second = super().turns(at_end)
        if self.effort_end:                                # the checkpoint: in front of the trailing effort turn
            first = first[:first.rindex("<|im_start|>system\nReasoning effort is set to low.")]
        return first, second


class PrefixWithTheCoderTemplateLowAtTheEnd(PrefixWithTheCoderTemplate):
    effort, effort_end = "low", True


if __name__ == "__main__":
    unittest.main()
