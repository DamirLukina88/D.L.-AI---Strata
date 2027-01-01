"""Upstream fixes of v0.2.49 in this fork's server, with upstream's tests: the end of the thinking (#12756, #10440)."""
import json
import unittest
import urllib.request
from pathlib import Path

from serve import frontend
from serve.frontend import ChatTemplate
from serve.server import ByteTokenizer, Service, serve
from serve.test_server import ThinkingEngine

ROOT = Path(__file__).resolve().parents[1]
TOOL = {"type": "function", "function": {"name": "search", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}


class EndOfThinking(unittest.TestCase):
    def test_12756_special_think_end_closes_reasoning_even_with_held_tool_prefix(self):
        """#12756: with tools declared and strict_think_end=True, an unclosed `<function=tools>` prefix held in
        OutputParser._held must not swallow a real special `</think>` token or strip its is_special=True flag."""
        tools = [{"type": "function", "function": {"name": "search", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]
        p = frontend.OutputParser(tools=tools, thinking=True, recover=True)
        p.strict_think_end = True
        evs = []
        evs += p.feed_token("Checking how ", is_special=False)
        evs += p.feed_token("<tool_call>\n<function=tools>", is_special=False)
        self.assertTrue(p._held, "expected _prefixed() to hold the bare prefix")
        evs += p.feed_token(" works before answering.", is_special=False)
        evs += p.feed_token("</think>", is_special=True)
        self.assertEqual(p.state, "content")
        evs += p.feed_token("\nFinal answer text.", is_special=False)
        evs += p.finish()
        content = "".join(e.text for e in evs if e.kind == "content")
        reasoning = "".join(e.text for e in evs if e.kind == "reasoning")
        self.assertEqual(content, "Final answer text.")
        self.assertIn("<function=tools>", reasoning)
        self.assertNotIn("Final answer text.", reasoning)

    def test_10440_literal_think_end_ignored_when_strict(self):
        p = frontend.OutputParser(thinking=True)
        p.strict_think_end = True
        evs1 = p.feed_token("mention </think> literally", is_special=False)
        self.assertEqual(p.state, "reasoning")
        self.assertTrue(any(e.kind == "reasoning" and "</think>" in e.text for e in evs1))
        # Real special </think> token closes reasoning cleanly
        p.feed_token("</think>", is_special=True)
        self.assertEqual(p.state, "content")


class Qwen4Tokenizer(ByteTokenizer):
    """`</think>` is one token of its own, as in Qwen4's tokenizer (248069); written as text it is other tokens.  The start
    of a call is one token too: only when it comes in one piece is it held back in the middle of a sentence."""
    SPECIALS = ByteTokenizer.SPECIALS + ["</think>", "<tool_call>\n<function=tools>"]


class HeldCallEngine(ThinkingEngine):
    """Its thinking mentions the start of a tool call, which the parser holds back, and then goes on or just stops."""
    THOUGHT = "Checking how <tool_call>\n<function=tools> works before answering, and more of it. "
    STOPS = False

    def generate(self, ids, max_new, sampling, cancel, embeddings=None):
        self.prompts.append(list(ids))
        done = self.tok.decode(ids).endswith("</think>\n\n")
        text = self.ANSWER if done else self.THOUGHT + ("" if self.STOPS else "</think>\n\n" + self.ANSWER)
        for t in self.tok.encode(text + "<|im_end|>", parse_special=True)[:max_new]:
            if cancel.is_set():
                return
            yield t


class EndsAfterAHeldCallEngine(HeldCallEngine):
    STOPS = True


class MentionsTheTagEngine(ThinkingEngine):
    """Its thinking has the letters `</think>` in it, as ordinary tokens, before the token that ends it."""
    def generate(self, ids, max_new, sampling, cancel, embeddings=None):
        self.prompts.append(list(ids))
        thought = self.tok.encode("The template writes </think>\n\nafter the thinking.")
        yield from thought + self.tok.encode("</think>\n\n" + self.ANSWER + "<|im_end|>", parse_special=True)


class TheServerEndsTheThinking(unittest.TestCase):
    """The same `</think>`, when the server writes it: at the thinking budget, and when the model stopped without one."""

    def answer(self, engine_class, **extra):
        tok = Qwen4Tokenizer()
        svc = Service(engine_class(tok), tok, ChatTemplate(ROOT / "serve/chat_template.jinja"))
        svc.family, svc.reasoning_close_retry, svc.tool_call_recovery = "qwen4", True, True
        httpd = serve(svc, port=0)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        body = {"model": "m", "messages": [{"role": "user", "content": "2+2?"}], "max_tokens": 400, "tools": [TOOL], **extra}
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/v1/chat/completions",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())["choices"][0]["message"]

    def test_at_the_budget_with_the_start_of_a_call_held_back(self):
        for budget in (44, 50, 60):
            with self.subTest(budget=budget):
                msg = self.answer(HeldCallEngine, reasoning_budget_tokens=budget)
                self.assertEqual(msg["content"], ThinkingEngine.ANSWER)
                self.assertNotIn(ThinkingEngine.ANSWER, msg["reasoning_content"])

    def test_10440_the_letters_of_the_tag_do_not_end_it(self):
        msg = self.answer(MentionsTheTagEngine)
        self.assertEqual(msg["content"], ThinkingEngine.ANSWER)
        self.assertEqual(msg["reasoning_content"].strip(), "The template writes </think>\n\nafter the thinking.")

    def test_after_a_stop_with_the_start_of_a_call_held_back(self):
        msg = self.answer(EndsAfterAHeldCallEngine)
        self.assertEqual(msg["content"], ThinkingEngine.ANSWER)
        self.assertNotIn(ThinkingEngine.ANSWER, msg["reasoning_content"])


if __name__ == "__main__":
    unittest.main()
