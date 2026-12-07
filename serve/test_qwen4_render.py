"""Qwen4-35B-A3B through serve: the vendored chat template (tests/data/qwen4/chat_template.jinja) rendered by serve's own paths (frontend.ChatTemplate, frontend.effort_kwargs and
thinking_enabled under the family "qwen4", Service.render_prompt), for the levels off / low / high / xhigh, the words that would make the template raise (medium, max, a conflicting pair),
the stop ids and the model card's sampling.  Another family's words are checked unchanged.  No engine, no tokenizer.

    python -m pytest serve/test_qwen4_render.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TERMINAL = Path(__file__).resolve().parents[1]
if str(TERMINAL) not in sys.path:
    sys.path.insert(0, str(TERMINAL))

from serve import frontend as FE  # noqa: E402
from serve import qwen4_dialect as D  # noqa: E402
from serve import server  # noqa: E402
from serve import config as http_api  # noqa: E402  (this fork: serve/config.py holds these names of upstream's serve/server_parts/http_api.py)

DATA = TERMINAL / "tests" / "data" / "qwen4"
GOLDEN = json.loads((DATA / "golden.json").read_text(encoding="utf-8"))
USER = [{"role": "user", "content": "What is the weather in Paris?"}]


class Qwen4Family(unittest.TestCase):
    """The module state of frontend (use_family) is set for the test and put back."""

    @classmethod
    def setUpClass(cls):
        cls.ct = FE.ChatTemplate(DATA / "chat_template.jinja")

    def setUp(self):
        FE.use_family("qwen4")
        self.addCleanup(FE.use_family, None)

    def render(self, **kw):
        """The prompt as serve renders it: Service.render_prompt makes the kwargs safe for the template (it raises on medium / max and on a conflicting pair)."""
        svc = object.__new__(server.Service)
        svc.hy4, svc.template, svc.stop_ids, svc.family = False, self.ct, set(), "qwen4"
        return svc.render_prompt(USER, None, kw)

    def request(self, word):
        """A client's reasoning effort word -> the prompt serve renders for it."""
        return self.render(**FE.effort_kwargs(word))


class Levels(Qwen4Family):
    def test_the_template_is_recognised_and_the_other_templates_are_not(self):
        self.assertTrue(self.ct._is_qwen4)
        self.assertFalse(FE.ChatTemplate(TERMINAL / "serve" / "chat_template.jinja")._is_qwen4)

    def test_a_request_with_no_level_is_the_templates_default_high(self):
        self.assertEqual(self.render(), GOLDEN["plain"]["string"])
        self.assertTrue(FE.thinking_enabled({}))

    def test_each_level_renders_the_reference_string(self):
        self.assertEqual(self.request("xhigh"), GOLDEN["effort_xhigh"]["string"])
        self.assertEqual(self.request("low"), GOLDEN["effort_low"]["string"])
        self.assertEqual(self.request("high"), GOLDEN["plain"]["string"])               # high is high here (Flash-Next's map sent it to xhigh)
        self.assertEqual(self.request("off"), GOLDEN["effort_off"]["string"])
        self.assertTrue(self.request("off").endswith("<think></think>"))               # off: the tail closes the thinking
        for level in ("xhigh", "low", "high"):
            self.assertTrue(self.request(level).endswith("<think>"), level)            # on: the tail opens it

    def test_the_words_clients_use_map_to_the_four_levels(self):
        for word, want in (("none", "off"), ("minimal", "off"), ("disabled", "off"), ("medium", "high"), ("max", "xhigh"), ("maximum", "xhigh"), ("XHIGH", "xhigh")):
            self.assertIn(f"Reasoning effort is set to {want}.", self.request(word), word)
        self.assertIn("Reasoning effort is set to off.", self.render(**FE.effort_kwargs(False)))
        with self.assertRaises(ValueError):
            FE.effort_kwargs("turbo")

    def test_a_kwargs_pair_that_would_raise_is_made_safe(self):
        self.assertEqual(self.render(reasoning_effort="medium"), GOLDEN["plain"]["string"])                  # medium would raise in the template
        self.assertIn("xhigh", self.render(reasoning_effort="max"))
        off = self.render(enable_thinking=False, reasoning_effort="high")                                    # the pair conflicts: thinking off wins
        self.assertEqual(off, GOLDEN["effort_off"]["string"])
        self.assertEqual(self.render(enable_thinking=True, reasoning_effort="off"), GOLDEN["effort_off"]["string"])               # the word off is thinking off
        self.assertEqual(self.render(reasoning_effort="off"), GOLDEN["effort_off"]["string"])
        self.assertEqual(self.render(enable_thinking=False), GOLDEN["thinking_false"]["string"])
        self.assertEqual(self.render(enable_thinking=True), GOLDEN["thinking_true"]["string"])

    def test_the_parser_starts_in_reasoning_only_when_the_prompt_ends_inside_think(self):
        for kw, want in (({}, True), ({"reasoning_effort": "low"}, True), ({"reasoning_effort": "xhigh"}, True), ({"enable_thinking": False}, False),
                         ({"reasoning_effort": "off"}, False), ({"reasoning_effort": "none"}, False), ({"reasoning_effort": "medium"}, True),
                         ({"enable_thinking": True, "reasoning_effort": "off"}, False)):
            self.assertEqual(FE.thinking_enabled(kw), want, kw)

    def test_the_tools_and_history_cases_render_through_serve_too(self):
        msgs = [{"role": "user", "content": "What is the weather in Paris?"}, {"role": "assistant", "content": "Sunny.", "reasoning_content": "Look it up."},
                {"role": "user", "content": "And Rome?"}]
        svc = object.__new__(server.Service)
        svc.hy4, svc.template, svc.stop_ids, svc.family = False, self.ct, set(), "qwen4"
        self.assertEqual(svc.render_prompt(msgs, None, {}), GOLDEN["history_reasoning"]["string"])
        self.assertEqual(svc.render_prompt(msgs, None, {"preserve_thinking": False}), GOLDEN["history_reasoning_nopreserve"]["string"])
        tools = [{"type": "function", "function": {"name": "search", "description": "Search.", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]
        rendered = self.ct.render(USER, tools=tools)                                      # (the raw template: the tool block is the Qwen3-coder XML form)
        self.assertIn("<tool_call>\n<function={function-name}>", rendered)
        self.assertTrue(rendered.startswith("<|im_start|>system\nReasoning effort is set to high.\n\n# Tools"))


class ServiceHooks(Qwen4Family):
    def service(self):
        svc = object.__new__(server.Service)
        svc.hy4 = False
        svc.template = self.ct
        svc.stop_ids = {248046}
        svc.family = None
        return svc

    def test_render_prompt_goes_through_the_dialect_for_the_family(self):
        svc = self.service()
        svc.set_family("qwen4")
        self.assertEqual(svc.family, "qwen4")
        self.assertEqual(svc.render_prompt(USER, None, {"reasoning_effort": "xhigh"}), GOLDEN["effort_xhigh"]["string"])
        self.assertEqual(svc.render_prompt(USER, None, {"reasoning_effort": "medium"}), GOLDEN["plain"]["string"])
        self.assertEqual(svc.render_prompt(USER, None, {"enable_thinking": False}), GOLDEN["effort_off"]["string"])
        self.assertEqual(svc.render_prompt(USER, None, {}), GOLDEN["plain"]["string"])

    def test_the_stop_ids_are_im_end_and_endoftext(self):
        svc = self.service()
        svc.set_family("qwen4")
        self.assertEqual(svc.stop_ids, {248046, 248044})
        self.assertEqual(D.EOS_IDS, (248046, 248044))

    def test_the_model_card_sampling_follows_the_thinking_state(self):
        thinking = http_api.model_card_sampling("qwen4exp_q4_lite", True)
        instruct = http_api.model_card_sampling("qwen4exp_q4_lite", False)
        self.assertEqual(thinking, {"temperature": 1.0, "top_p": 0.95, "top_k": 20})
        self.assertEqual(instruct, {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5})
        for key, value in D.SAMPLING_THINKING.items():
            if key in thinking:
                self.assertEqual(thinking[key], value)
        for key, value in D.SAMPLING_NON_THINKING.items():
            if key in instruct:
                self.assertEqual(instruct[key], value)
        self.assertEqual(http_api.model_card_sampling("qwen4exp_q4_lite", False, greedy=True), {"temperature": 0.7, "top_p": 0.8, "top_k": 20})      # a greedy request keeps no penalty
        self.assertEqual(http_api.default_model_name({"arch": "qwen4exp_q4_lite"}), "qwen4-35b-a3b")

    def test_flash_next_words_are_untouched(self):
        FE.use_family(None)
        self.assertEqual(FE.effort_kwargs("high"), {"reasoning_effort": "xhigh"})
        self.assertEqual(FE.effort_kwargs("medium"), {"reasoning_effort": "medium"})
        self.assertEqual(FE.effort_kwargs("none"), {"enable_thinking": False})
        self.assertEqual(http_api.model_card_sampling("qwen4exp", True), {})      # this fork's card table holds only Qwen4 (serve/config.py): Flash-Next's sampling stays its config's
        svc = self.service()
        svc.set_family(None)
        self.assertEqual(svc.stop_ids, {248046})


class ThinkingOffAtTheEnd(Qwen4Family):
    """chat_template_kwargs {"thinking_off_at_end": true} (this fork, 2026-12-06): the first sentence keeps the level,
    the prompt ends with the template's off form, and the parser and the card's sampling treat it as thinking off."""

    def kwargs(self, effort, flag=True):
        req = {"model": "m", "messages": USER, "reasoning_effort": effort}
        if flag:
            req["chat_template_kwargs"] = {"thinking_off_at_end": True}
        return FE.openai_to_messages(req)[2]

    def test_the_top_keeps_the_level_and_the_end_is_off(self):
        for level in ("low", "high", "xhigh"):
            kw = self.kwargs(level)
            out = self.render(**kw)
            on = self.render(**self.kwargs(level, flag=False))
            self.assertEqual(out, on + "</think>", level)                          # the same prompt, closed at the end
            self.assertIn(f"Reasoning effort is set to {level}.", out)
            self.assertFalse(FE.thinking_enabled(kw), level)                      # the parser starts in the answer
            self.assertTrue(FE.thinking_enabled(self.kwargs(level, flag=False)), level)

    def test_the_template_never_sees_the_flag(self):
        self.assertNotIn(D.OFF_AT_END, D.template_kwargs(self.kwargs("low")))

    def test_thinking_off_with_the_flag_is_plain_off(self):
        self.assertEqual(self.render(**self.kwargs("off")), GOLDEN["effort_off"]["string"])

    def test_the_answer_is_the_history_the_next_turn_renders(self):
        # the reply generated after "<think></think>" is that turn's history at any level: the next prompt extends it
        kw = self.kwargs("high")
        answered = self.render(**kw) + "Sunny.<|im_end|>\n"
        turn = USER + [{"role": "assistant", "content": "Sunny."}, {"role": "user", "content": "Thanks!"}]
        svc = object.__new__(server.Service)
        svc.hy4, svc.template, svc.stop_ids, svc.family = False, self.ct, set(), "qwen4"
        self.assertTrue(svc.render_prompt(turn, None, self.kwargs("high", flag=False)).startswith(answered))

    def test_other_families_ignore_it(self):
        FE.use_family(None)
        self.assertNotIn("thinking_off_at_end", self.kwargs("low"))


TOOLS = [{"type": "function", "function": {"name": "get_weather", "description": "Weather for a city.",
                                           "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}},
         {"type": "function", "function": {"name": "pc_music__pc_play_music", "description": "Play music.",
                                           "parameters": {"type": "object", "properties": {
                                               "query": {"type": "string"}, "volume": {"type": "integer"}}}}}]


class PromptTools(Qwen4Family):
    """chat_template_kwargs {"prompt_tools": [names]} (this fork, 2026-12-07): the system header lists only the named
    tools; every declared tool stays callable with typed arguments; without the key the prompt is as before."""

    def kwargs(self, names=None, effort="high"):
        req = {"model": "m", "messages": USER, "reasoning_effort": effort, "tools": TOOLS}
        if names is not None:
            req["chat_template_kwargs"] = {"prompt_tools": names}
        return FE.openai_to_messages(req)[2]

    def render_with(self, messages, kw):
        svc = object.__new__(server.Service)
        svc.hy4, svc.template, svc.stop_ids, svc.family = False, self.ct, set(), "qwen4"
        return svc.render_prompt(messages, TOOLS, kw)

    def test_only_the_named_tools_are_in_the_header(self):
        out = self.render_with(USER, self.kwargs(["get_weather"]))
        self.assertIn('"name": "get_weather"', out)
        self.assertNotIn("pc_music__pc_play_music", out)
        self.assertEqual(self.render_with(USER, self.kwargs([])).count("<tools>"), 0)      # none named: no tool block

    def test_without_the_key_the_prompt_is_unchanged(self):
        kw = self.kwargs()
        self.assertNotIn(D.PROMPT_TOOLS, kw)
        self.assertEqual(self.render_with(USER, kw), self.ct.render(messages=USER, tools=TOOLS, add_generation_prompt=True,
                                                                    **D.template_kwargs(kw)))
        self.assertEqual(self.render_with(USER, self.kwargs(["get_weather", "pc_music__pc_play_music"])),
                         self.render_with(USER, kw))                     # every tool named: the same prompt

    def test_the_template_never_sees_the_key(self):
        self.assertNotIn(D.PROMPT_TOOLS, D.template_kwargs(self.kwargs(["get_weather"])))

    def test_a_tool_left_out_of_the_header_is_still_a_typed_call(self):
        p = FE.OutputParser(thinking=False, tools=TOOLS, declared_only=True)
        evs = p.feed("<tool_call>\n<function=pc_music__pc_play_music>\n<parameter=query>\nQueen\n</parameter>\n"
                     "<parameter=volume>\n40\n</parameter>\n</function>\n</tool_call>") + p.finish("stop")
        self.assertEqual([(e.call.name, e.call.arguments) for e in evs if e.kind == "tool_call"],
                         [("pc_music__pc_play_music", {"query": "Queen", "volume": 40})])

    def test_a_turned_on_tool_keeps_the_earlier_prompt_a_prefix(self):
        # turn 1 had only get_weather; pc_music came on in the turn and is declared from then on, header unchanged
        before = self.render_with(USER, self.kwargs(["get_weather"]))
        turn = USER + [{"role": "assistant", "content": "Playing.", "reasoning_content": ""},
                       {"role": "user", "content": "Louder."}]
        after = self.render_with(turn, self.kwargs(["get_weather"]))
        self.assertTrue(after.startswith(before[:before.rindex("<|im_start|>assistant")]))
        self.assertEqual(before.split("<|im_end|>")[0], after.split("<|im_end|>")[0])   # the same system header

    def test_hy4_and_inkling_ignore_it(self):
        for family in ("hy4", "inkling2"):                               # (the Qwen form takes it too: serve/test_coder_prompt_tools.py)
            FE.use_family(family)
            self.assertNotIn("prompt_tools", self.kwargs(["get_weather"]), family)
        FE.use_family("qwen4")
        req = {"model": "m", "messages": USER, "tools": TOOLS, "chat_template_kwargs": {"prompt_tools": "get_weather"}}
        self.assertNotIn("prompt_tools", FE.openai_to_messages(req)[2])  # not a list of names: ignored


if __name__ == "__main__":
    unittest.main()
