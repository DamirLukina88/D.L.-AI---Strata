"""Upstream fixes of v0.2.49 in this fork's server, with upstream's tests: the end of the thinking (#12756)."""
import unittest

from serve import frontend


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


if __name__ == "__main__":
    unittest.main()
