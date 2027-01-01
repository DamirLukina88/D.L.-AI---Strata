"""Charts and diagrams in Ray's answers, the part outside the page: the rule in his prompt (dl_prompt.py CHART_RULE) and what
a terminal shows for a chart (dl_chart_text.py).  The drawing itself: test_web_charts.js.  No GPU, no server."""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import dl_prompt
from dl_chart_text import ChartText, chart_lines

HERE = Path(__file__).resolve().parent
COSTS = {"type": "bar", "title": "Subscriptions", "unit": "€", "labels": ["Netflix", "Music", "News"],
         "series": [{"name": "Price", "values": [12.99, 10.99, 7.99]}], "total": True}


def block(d, **more) -> str:
    return "```chart\n" + json.dumps({**d, **more}, ensure_ascii=False) + "\n```"


class ChartRule(unittest.TestCase):
    def test_in_the_prompt_and_out_with_the_switch(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("DL_CHARTS", None)
            self.assertIn(dl_prompt.CHART_RULE, dl_prompt.build_dl_system_prompt(Path("/tmp")))
            self.assertIn("chart or mermaid block", dl_prompt.voice_note())
            self.assertIn("chart or mermaid block", dl_prompt.voice_note(thinking=False))
            self.assertIn("no chart or mermaid block", dl_prompt.voice_note(charts=False))         # the phone's voice drawer draws nothing
            self.assertNotIn("add one chart", dl_prompt.voice_note(charts=False))
            os.environ["DL_CHARTS"] = "0"                      # until 2027-01-01 a spoken prompt still asked for the blocks
            for text in (dl_prompt.build_dl_system_prompt(Path("/tmp")), dl_prompt.voice_note(), dl_prompt.voice_note(thinking=False), dl_prompt.voice_note(charts=False)):
                self.assertNotIn("chart", text)
                self.assertNotIn("mermaid", text)
            self.assertIn("would say them. Speak only English", dl_prompt.voice_note(thinking=False))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_draws_its_example(self):
        example = re.search(r"this JSON: (\{.*?\"total\": true\})", dl_prompt.CHART_RULE)[1]
        page = """const src = require("./web_app_source").appJsText(), from = src.indexOf("const CHART_COLOURS");
const draw = new Function("esc", "icon", src.slice(from, src.indexOf("// as wide as the answers are now", from)) + "; return chartFigure;")(String, () => "");
process.stdout.write(draw(process.argv[1]));"""
        drawn = subprocess.run(["node", "-e", page, example], capture_output=True, text=True, check=True, cwd=HERE).stdout
        self.assertTrue(drawn.startswith("<figure"), drawn[:200])
        self.assertIn("Total: 590 kWh", drawn)


class InATerminal(unittest.TestCase):
    def test_a_chart_is_a_table_with_its_total(self):
        self.assertEqual(chart_lines(json.dumps(COSTS)), [
            "Subscriptions (€)",
            "  Netflix  12.99  " + "█" * 24,
            "  Music    10.99  " + "█" * 20,
            "  News      7.99  " + "█" * 15,
            "  Total    31.97"])

    def test_shares_several_series_gaps_and_numbers_as_they_were_written(self):
        pie = chart_lines(json.dumps({"type": "pie", "title": "Costs", "labels": ["Rent", "Food"], "series": [{"values": [950.5, 480]}]}))
        self.assertEqual([" ".join(line.replace("█", "").split()) for line in pie], ["Costs", "Rent 950.5 66.4%", "Food 480 33.6%", "Total 1,430.5"])
        two = chart_lines(json.dumps({"type": "line", "labels": ["Mo", "Tu"], "series": [{"name": "In", "values": [0.0845, None]}, {"values": [-3, 1450000000]}]}))
        self.assertEqual([" ".join(line.split()) for line in two], ["Chart", "In Series 2", "Mo 0.0845 -3", "Tu – 1,450,000,000"])
        self.assertEqual(chart_lines(json.dumps({"labels": ["a", "b"], "series": [{"values": [0.1, 0.2]}], "total": True}))[-1].split(), ["Total", "0.3"])

    def test_what_is_no_chart_stays_as_it_is(self):
        for body in ("", "[]", "{", '{"labels": ["a"]}', '{"labels": "ab", "series": [{"values": [1, 2]}]}', '{"labels": ["a", "b"], "series": [{"values": "12"}]}',
                     '{"labels": ["a", "b"], "series": "x"}', '{"labels": ["a"], "series": [{"values": [1, 2]}]}', '{"labels": ["a"], "series": [{"values": ["x"]}]}',
                     '{"labels": ["a"], "series": [{"values": [NaN]}]}', '{"labels": ["a"], "series": [{"values": [true]}]}', "[" * 100000):
            with self.subTest(body=body[:60]):
                self.assertIsNone(chart_lines(body))
                text = f"```chart\n{body}\n```\nafter"
                shown = ChartText()
                self.assertEqual(shown.feed(text) + shown.end(), text)

    def test_no_control_characters_from_the_model(self):
        lines = chart_lines(json.dumps({**COSTS, "title": "a\x1b[2Jb\x07", "labels": ["\x1b]0;x\x07", "b\n\nc", "d"]}))
        self.assertNotRegex("".join(lines), r"[\x00-\x1f\x7f]")

    def test_the_rest_of_the_answer_passes_through_in_any_pieces(self):
        table = "\n".join(chart_lines(json.dumps(COSTS)))
        for text, want in {
            f"Here:\n\n{block(COSTS)}\n\nDone.": f"Here:\n\n{table}\n\nDone.",
            f"{block(COSTS)}\n{block(COSTS)}": f"{table}\n{table}",
            f"a\u2028b\x0c\n{block(COSTS)}": f"a\u2028b\x0c\n{table}",
            f"1. Costs:\n   {block(COSTS).replace(chr(10), chr(10) + '   ')}\n2. Next": f"1. Costs:\n{table}\n2. Next",
            block(COSTS).removesuffix("\n```"): table,                                     # its end is missing
            '```chart\n{"type": "bar", "la': '```chart\n{"type": "bar", "la',                 # the answer was cut off
            "```js\nlet a;\n```\n`x` ``y``\n```charts\n1\n```\n  \n``": "```js\nlet a;\n```\n`x` ``y``\n```charts\n1\n```\n  \n``",
            "```mermaid\nflowchart TD\nA --> B\n```": "```mermaid\nflowchart TD\nA --> B\n```",
        }.items():
            for size in (1, 2, 3, 7, 5000):
                with self.subTest(text=text[:40], size=size):
                    shown = ChartText()
                    got = "".join(shown.feed(text[i:i + size]) for i in range(0, len(text), size)) + shown.end()
                    self.assertEqual(got, want)

    def test_other_text_is_not_held_back(self):
        shown = ChartText()
        self.assertEqual([shown.feed(p) for p in ("He", "llo", " there\n", "`", "``js\n")], ["He", "llo", " there\n", "", "```js\n"])


if __name__ == "__main__":
    unittest.main()
