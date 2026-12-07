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

    def test_the_bare_form_shows_the_function_object(self):
        msgs = self.convo()
        P.conversation_tools(msgs, CORE, note_form="bare")
        msgs.append({"role": "user", "content": "now play"})
        sent, header = P.conversation_tools(msgs, [*CORE, MUSIC], note_form="bare")
        note = msgs[-1]["content"]
        self.assertIn("\n" + json.dumps(MUSIC["function"], ensure_ascii=False) + "\n", note)
        self.assertNotIn('"type": "function"', note)
        self.assertEqual(names(sent), [*names(CORE), "pc_music__pc_play_music"])   # declared as Ray's tools are
        P.conversation_tools(msgs, [*CORE, MUSIC], note_form="bare")
        self.assertEqual(msgs[-1]["content"], note)                    # shown once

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
        self.assertEqual(header, names(CORE))                  # its note is still in the conversation: it stays late
        self.assertEqual(list(msgs[0][P.TOOLS_LATE]), ["pc_music__pc_play_music"])
        self.assertEqual(names(sent), [*names(CORE), "pc_music__pc_play_music"])
        msgs[1:] = [{"role": "user", "content": "b"}]               # a handoff: the notes are gone with the turns
        msgs[0] = {"role": "system", "content": "s3", "dl_frozen": True}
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


class RebuiltHeader(unittest.TestCase):
    """A rebuilt system prompt (a compaction, /rewind, /edit, /branch) starts a new header; the tools whose <new_tools>
    notes are still in the conversation stay declared and out of it, so a call to one reaches revive (Antigravity
    audit 2026-12-07: they were dropped, or baked into the header when still on)."""

    def test_noted_tools_stay_declared_and_out_of_the_header(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]
        P.conversation_tools(msgs, CORE)
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "play"}]
        P.conversation_tools(msgs, [*CORE, MUSIC])                     # shown at the end
        msgs[0] = {"role": "system", "content": "s2"}                  # rebuilt: no header kept
        declared, header = P.conversation_tools(msgs, CORE)            # the music server went off meanwhile
        self.assertEqual(header, names(CORE))
        self.assertEqual(names(declared), [*names(CORE), "pc_music__pc_play_music"])
        self.assertEqual(msgs[-1]["content"].count("<new_tools>"), 1)  # not shown again
        msgs[0] = {"role": "system", "content": "s3"}
        _d, header = P.conversation_tools(msgs, [*CORE, MUSIC])        # on again: still not in the header
        self.assertEqual(header, names(CORE))
        self.assertEqual(msgs[-1]["content"].count("<new_tools>"), 1)

    def test_a_changed_tool_is_shown_again(self):
        msgs = [{"role": "system", "content": "s", P.TOOLS_HEAD: CORE, P.TOOLS_LATE: {}},
                {"role": "user", "content": "play" + P.new_tools_note([MUSIC])}]
        msgs[0] = {"role": "system", "content": "s2"}
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "again"}]
        P.conversation_tools(msgs, [*CORE, tool("pc_music__pc_play_music", "Play music, now with volume.")])
        self.assertIn("now with volume", msgs[-1]["content"])

    def test_a_bare_note_reads_back_as_the_wrapped_tool(self):
        """DL_TOOLS_NOTE_FORM=bare (the coder): the note lists the function object alone; read back, it is the tool
        as Ray declares it, with the same hash, so it is not shown again."""
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "play" + P.new_tools_note([MUSIC], "bare")}]
        self.assertEqual(P.noted_tools(msgs), {"pc_music__pc_play_music": [P._tool_hash(MUSIC), MUSIC]})

    def test_old_wrapped_notes_still_count(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "play" + P.new_tools_note([MUSIC])}]
        self.assertEqual(P.noted_tools(msgs), {"pc_music__pc_play_music": [P._tool_hash(MUSIC), MUSIC]})

    def test_text_that_only_looks_like_a_note_in_an_answer_is_ignored(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "assistant", "content": P.new_tools_note([MUSIC])},
                {"role": "user", "content": "hi"}]
        self.assertEqual(P.noted_tools(msgs), {})


class QuotedPrompts(unittest.TestCase):
    """A quote of what the user asked leaves Ray's notes out: a handoff's task line quoted a <new_tools> note,
    flattened and cut mid-tool (isolated daemon, 2026-12-07)."""

    def test_the_notes_are_left_out(self):
        import dl_effort
        import dl_finish
        text = "second again" + P.new_tools_note([MUSIC]) + dl_effort.effort_note("low")
        msgs = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"},
                {"role": "user", "content": text}]
        self.assertEqual(dl_finish._latest_task(msgs), "EARLIER MESSAGE (context):\nfirst\n\nLATEST MESSAGE:\nsecond again")
        self.assertEqual(P.without_notes("a" + P.memory_note("<m>x</m>", "<m>y</m>")), "a")
        self.assertEqual(P.without_notes("ask about <new_tools> as a word"), "ask about <new_tools> as a word")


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
        (d / "bare-model.json").write_text(json.dumps({"settings": {"DL_TOOLS_AT_END": 1, "DL_TOOLS_NOTE_FORM": "bare"}}))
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

    def test_the_profile_picks_the_note_form(self):
        for model, form in (("at-end-model", '"type": "function"'), ("bare-model", None)):
            dl_profile.use_model(model)
            msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "hi"}]
            self.send(msgs, CORE)
            msgs.append({"role": "user", "content": "play"})
            self.send(msgs, [*CORE, MUSIC])
            note = msgs[-1]["content"][msgs[-1]["content"].index("<new_tools>"):]
            if form:
                self.assertIn(form, note, model)
            else:
                self.assertIn(json.dumps(MUSIC["function"], ensure_ascii=False), note, model)
                self.assertNotIn('"type": "function"', note, model)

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

    note_form = "wrapped"                   # the model's DL_TOOLS_NOTE_FORM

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
        tools, header = P.conversation_tools(msgs, CORE, note_form=self.note_form) if at_end else (CORE, None)
        first = self.prompt(msgs, tools, header)
        msgs += [{"role": "assistant", "content": "", "reasoning_content": "Turn on pc_music.",
                  "tool_calls": [{"id": "c1", "type": "function",
                                  "function": {"name": "mcp", "arguments": {"action": "enable", "server": "pc_music"}}}]},
                 {"role": "tool", "tool_call_id": "c1", "content": "pc_music is on."}]
        active = [*CORE, MUSIC]
        tools, header = P.conversation_tools(msgs, active, note_form=self.note_form) if at_end else (active, None)
        return first, self.prompt(msgs, tools, header)

    def music_lines(self, note_form):
        """The prompt's line for the music tool: in the header (on from the start), and in a note (on later)."""
        msgs = [{"role": "system", "content": "You are Ray.", "dl_frozen": True}, {"role": "user", "content": "hi"}]
        tools, header = P.conversation_tools(msgs, [*CORE, MUSIC], note_form=note_form)
        in_header = self.prompt(msgs, tools, header)
        msgs = [{"role": "system", "content": "You are Ray.", "dl_frozen": True}, {"role": "user", "content": "hi"}]
        P.conversation_tools(msgs, CORE, note_form=note_form)
        msgs.append({"role": "user", "content": "play"})
        tools, header = P.conversation_tools(msgs, [*CORE, MUSIC], note_form=note_form)
        in_note = self.prompt(msgs, tools, header)

        def line(prompt):
            found = [x for x in prompt.splitlines() if "pc_music__pc_play_music" in x]
            self.assertEqual(len(found), 1, found)
            return found[0]
        return line(in_header), line(in_note)

    def test_the_note_line_equals_the_header_line(self):
        """A tool shown later is listed exactly as the template lists the header's tools."""
        header_line, note_line = self.music_lines(self.note_form)
        self.assertEqual(note_line, header_line)

    def test_the_earlier_prompt_stays_a_prefix(self):
        first, second = self.turns(at_end=True)
        self.assertTrue(second.startswith(first), "the prompt changed before its end")
        self.assertIn("<new_tools>", second[len(first):])
        self.assertIn('"name": "pc_music__pc_play_music"', second[len(first):])
        self.assertNotIn("pc_music__pc_play_music", second.split("<|im_end|>")[0])     # not in the header

    def test_without_the_setting_the_header_changes(self):
        first, second = self.turns(at_end=False)
        self.assertFalse(second.startswith(first))                  # today's behaviour: the whole prompt is read again

    def test_conversations_routed_to_different_servers_share_the_system_block(self):
        """Routing on: the router turned pc_music on for one conversation and weather for another before their first
        call.  With late_only, both headers are the built-in tools, so the system block (the engine's root) is the
        same text and a new conversation reuses it."""
        base = [tool("run_command"), tool("mcp")]
        weather = tool("weather__get", "Weather.")

        def first_prompt(routed, text):
            msgs = [{"role": "system", "content": "You are Ray.", "dl_frozen": True}, {"role": "user", "content": text}]
            tools, header = P.conversation_tools(msgs, [*base, routed], late_only={routed["function"]["name"]})
            self.assertIn("<new_tools>", msgs[1]["content"])
            return self.prompt(msgs, tools, header)

        a = first_prompt(MUSIC, "play my liked songs")
        b = first_prompt(weather, "weather in Zagreb?")
        self.assertEqual(a.split("<|im_end|>")[0], b.split("<|im_end|>")[0])


class RoutedAtStart(unittest.TestCase):
    """A server on from the conversation's start (the router, a prompt's origin) is shown at the end, not in the
    header; the fixed set stays in the header (McpRegistry.late_names)."""

    def test_routed_tools_go_in_the_first_messages_note(self):
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "play music"}]
        sent, header = P.conversation_tools(msgs, [*CORE, MUSIC], late_only={"pc_music__pc_play_music"})
        self.assertEqual(header, names(CORE))
        self.assertEqual(names(sent), [*names(CORE), "pc_music__pc_play_music"])
        self.assertIn("<new_tools>", msgs[1]["content"])
        self.assertIn('"name": "pc_music__pc_play_music"', msgs[1]["content"])

    def test_late_only_does_not_move_a_header_tool_later(self):
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "hi"}]
        P.conversation_tools(msgs, CORE)
        msgs += [{"role": "assistant", "content": "hello"}, {"role": "user", "content": "weather?"}]
        sent, header = P.conversation_tools(msgs, CORE, late_only={"weather__get"})
        self.assertEqual(header, names(CORE))                        # recorded once; never rebuilt
        self.assertNotIn("<new_tools>", msgs[-1]["content"])

    def test_late_names_leaves_out_fixed_and_default_servers(self):
        reg = object.__new__(dl_mcp.McpRegistry)
        reg.lock = __import__("threading").RLock()
        reg.routes = {"weather__get": ("weather", "get"), "pc_music__play": ("pc_music", "play"),
                      "clock__now": ("clock", "now")}
        reg.catalog = {"weather": mock.Mock(default_on=False), "pc_music": mock.Mock(default_on=False),
                       "clock": mock.Mock(default_on=True)}
        with mock.patch.object(dl_mcp, "fixed_servers", return_value=["weather"]):
            self.assertEqual(reg.late_names(), {"pc_music__play"})


class PrefixWithTheCoderTemplate(PrefixWithTheRealTemplate):
    """The same on the coder's template (Qwen3.8-Flash-Next IQ1_M, the Qwen form: family None, 2026-12-07), at the
    default effort and at a low one with #458's effort at the end: there the engine checkpoints in front of the
    effort's trailing system turn, so the prompt up to that turn is what must stay a prefix."""

    effort, effort_end = "high", False
    note_form = "bare"                      # the coder's profile: its template prints each tool unwrapped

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

    def test_a_wrapped_note_differs_from_the_coder_header(self):
        """What DL_TOOLS_NOTE_FORM=bare fixes: the default note wraps the tool; the coder's header does not."""
        header_line, note_line = self.music_lines("wrapped")
        self.assertNotEqual(note_line, header_line)
        self.assertTrue(header_line.startswith('{"name": '), header_line)


class PrefixWithTheCoderTemplateLowAtTheEnd(PrefixWithTheCoderTemplate):
    effort, effort_end = "low", True


if __name__ == "__main__":
    unittest.main()
