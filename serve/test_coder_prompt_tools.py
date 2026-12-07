"""chat_template_kwargs {"prompt_tools": [names]} on the coder (Qwen3.8-Flash-Next IQ1_M, the Qwen form: family None),
with its own chat template (tests/data/qwen3next-coder/chat_template.jinja) and #458's effort at the end: the system
header lists only the named tools, every declared tool stays a typed call, the template never sees the key, and
without the key every render is as before.  Qwen4's own checks are serve/test_qwen4_render.py PromptTools.  No engine,
no tokenizer (the byte tokenizer).

    python -m pytest serve/test_coder_prompt_tools.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from serve import frontend as FE  # noqa: E402
from serve import qwen4_dialect as D  # noqa: E402
from serve.server import ByteTokenizer, MockEngine, Service  # noqa: E402

TEMPLATE = ROOT / "tests" / "data" / "qwen3next-coder" / "chat_template.jinja"

TOOLS = [{"type": "function", "function": {"name": "get_weather", "description": "Weather for a city.",
                                           "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}},
         {"type": "function", "function": {"name": "pc_music__pc_play_music", "description": "Play music.",
                                           "parameters": {"type": "object", "properties": {
                                               "query": {"type": "string"}, "volume": {"type": "integer"}}}}}]
CHAT = [{"role": "system", "content": "You are Ray."},
        {"role": "user", "content": "What is the weather in Paris?"}]


class SpyTemplate(FE.ChatTemplate):
    """The coder's template, keeping the keyword names of every render."""

    def __init__(self, path):
        super().__init__(path)
        self.seen = []

    def render(self, messages, tools=None, add_generation_prompt=True, **kwargs):
        self.seen.append(set(kwargs))
        return super().render(messages, tools=tools, add_generation_prompt=add_generation_prompt, **kwargs)


class CoderPromptTools(unittest.TestCase):

    def setUp(self):
        FE.use_family(None)                                # the coder: the Qwen form
        self.addCleanup(FE.use_family, None)
        self.tok = ByteTokenizer()
        self.ct = SpyTemplate(TEMPLATE)
        self.svc = Service(MockEngine(self.tok, "ok", max_context=1 << 20), self.tok, self.ct)
        self.assertIsNone(self.svc.family)

    def request(self, names=None, effort=None, messages=CHAT):
        req = {"model": "m", "messages": messages, "tools": TOOLS}
        if effort is not None:
            req["reasoning_effort"] = effort
        if names is not None:
            req["chat_template_kwargs"] = {"prompt_tools": names}
        return FE.openai_to_messages(req)

    def render(self, names=None, effort=None, end=False, messages=CHAT):
        msgs, tools, kw = self.request(names, effort, messages)
        self.svc.effort_end = end
        return self.svc.render_prompt(msgs, tools, kw)

    def header(self, text):
        return text.split("<|im_end|>")[0]

    CASES = [(None, False), ("low", False), ("low", True), (False, True)]   # plain; #458 history / full / mine; thinking off

    def test_only_the_named_tools_are_in_the_header(self):
        for effort, end in self.CASES:
            with self.subTest(effort=effort, end=end):
                out = self.render(["get_weather"], effort, end)
                self.assertIn('"name": "get_weather"', self.header(out))
                self.assertNotIn("pc_music__pc_play_music", out)
                self.assertIn("You are Ray.", self.header(out))
                none = self.render([], effort, end)
                self.assertNotIn("<tools>", none)                         # none named: no tool block
        low = self.render(["get_weather"], "low", True)
        self.assertIn("Reasoning effort is set to xhigh", self.header(low))   # #458: the top stays the default's
        self.assertIn("<|im_start|>system\nReasoning effort is set to low.", low[-400:])

    def test_without_the_key_the_prompt_is_unchanged(self):
        msgs, tools, kw = self.request()
        self.assertNotIn(D.PROMPT_TOOLS, kw)
        self.assertEqual(self.render(), self.ct.render(msgs, tools=tools, **kw))
        for effort, end in self.CASES:
            with self.subTest(effort=effort, end=end):
                plain = self.render(None, effort, end)
                # every tool named: the same prompt as no key
                self.assertEqual(self.render(["get_weather", "pc_music__pc_play_music"], effort, end), plain)
                self.assertEqual(self.render(["pc_music__pc_play_music", "get_weather"], effort, end), plain)  # the request's order
        # #458's renders without the key, written out as before this change
        msgs, tools, kw = self.request(effort="low")
        self.svc.effort_end = True
        base = {k: v for k, v in kw.items() if k not in ("reasoning_effort", "enable_thinking")}
        history = self.ct.render(msgs, tools=tools, add_generation_prompt=False, **base)
        full = self.ct.render(msgs, tools=tools, add_generation_prompt=True, **kw)
        mine = self.ct.render(msgs, tools=tools, add_generation_prompt=False, **kw)
        self.assertEqual(self.render(None, "low", True),
                         history + "<|im_start|>system\nReasoning effort is set to low. Keep your thinking brief and focused, "
                         "moving directly to the conclusion without unnecessary elaboration.<|im_end|>\n" + full[len(mine):])

    def test_the_template_never_sees_the_key(self):
        for effort, end in self.CASES:
            with self.subTest(effort=effort, end=end):
                self.ct.seen.clear()
                self.render(["get_weather"], effort, end)
                self.assertTrue(self.ct.seen)
                self.assertFalse([s for s in self.ct.seen if D.PROMPT_TOOLS in s])
        self.ct.seen.clear()
        msgs, tools, kw = self.request(["get_weather"], "low", CHAT + [{"role": "user", "content": "And Rome?"}])
        self.svc.effort_end = True
        req = {"strata_prefix": {"messages": 2}}
        self.svc.prepare(msgs, tools, kw, 16, req=req)                  # head_ids too
        self.assertGreater(len(self.ct.seen), 1)
        self.assertFalse([s for s in self.ct.seen if D.PROMPT_TOOLS in s])

    def test_a_tool_left_out_of_the_header_is_still_a_typed_call(self):
        _, tools, kw = self.request(["get_weather"])
        self.assertEqual([D.tool_name(t) for t in tools],
                         ["get_weather", "pc_music__pc_play_music"])    # the parser gets every declared tool
        p = self.svc.parser_cls(thinking=False, tools=tools, declared_only=True)
        evs = p.feed("<tool_call>\n<function=pc_music__pc_play_music>\n<parameter=query>\nQueen\n</parameter>\n"
                     "<parameter=volume>\n40\n</parameter>\n</function>\n</tool_call>") + p.finish("stop")
        self.assertEqual([(e.call.name, e.call.arguments) for e in evs if e.kind == "tool_call"],
                         [("pc_music__pc_play_music", {"query": "Queen", "volume": 40})])

    def test_head_ids_agrees_with_render_prompt(self):
        turn = CHAT + [{"role": "assistant", "content": "Sunny.", "reasoning_content": ""},
                       {"role": "user", "content": "Play some Queen."}]
        for effort, end in self.CASES:
            for names in (None, ["get_weather"]):
                with self.subTest(effort=effort, end=end, names=names):
                    msgs, tools, kw = self.request(names, effort, turn)
                    self.svc.effort_end = end
                    ids = self.svc.encode_prompt(msgs, tools, kw)
                    req = {"strata_prefix": {"messages": 3}}
                    self.svc.prepare(msgs, tools, kw, 16, req=req)
                    n = req["strata_prefix"].get("tokens")
                    self.assertTrue(n, req)
                    text = self.tok.decode(ids[:n], errors="replace")
                    self.assertTrue(text.endswith("Sunny.<|im_end|>\n"), text[-60:])   # the whole history, header included
                    self.assertEqual("pc_music__pc_play_music" in text, names is None)

    def test_a_turned_on_tool_keeps_the_earlier_prompt_a_prefix(self):
        for effort, end in self.CASES:
            with self.subTest(effort=effort, end=end):
                before = self.render(["get_weather"], effort, end)
                turn = CHAT + [{"role": "assistant", "content": "Sunny.", "reasoning_content": ""},
                               {"role": "user", "content": "Play some Queen."}]
                after = self.render(["get_weather"], effort, end, turn)
                self.assertEqual(self.header(before), self.header(after))
                cut = before.index("<|im_start|>user")
                self.assertTrue(after.startswith(before[:cut]))
                # without the key the new tool lands in the header and the start differs
                self.assertNotEqual(self.header(self.render(["get_weather"], effort, end)),
                                    self.header(self.render(None, effort, end, turn)))

    def test_hy4_and_inkling_ignore_it(self):
        for family in ("hy4", "inkling2"):
            FE.use_family(family)
            self.assertNotIn(D.PROMPT_TOOLS, self.request(["get_weather"])[2], family)
        FE.use_family(None)
        req = {"model": "m", "messages": CHAT, "tools": TOOLS, "chat_template_kwargs": {"prompt_tools": "get_weather"}}
        self.assertNotIn(D.PROMPT_TOOLS, FE.openai_to_messages(req)[2])  # not a list of names: ignored


if __name__ == "__main__":
    unittest.main()
