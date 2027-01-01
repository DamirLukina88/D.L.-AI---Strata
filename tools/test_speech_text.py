"""tools/test_speech_text.py - what Ray says for what the model wrote.  The server (serve/speech.py) and the web app
(serve/web/app-02-tts.js) each clean the text before it is spoken, with the same steps: both are checked here, against
the same list.  The phone's (SpeechCleaner.kt) has its own test.  No GPU, no server, no Piper.

    python tools/test_speech_text.py
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from serve.speech import clean_for_speech  # noqa: E402

CHART = '```chart\n{"type": "bar", "title": %s, "labels": ["a", "b"], "series": [{"name": "x", "values": [1, 2]}]}\n```'
SPOKEN = {
    # money: "5 dollars million" and "1 dollars, 299.99" until 2027-01-01
    "It costs $5 million.": "It costs 5 million dollars.",
    "$1,299.99 in all": "1,299.99 dollars in all",
    "$20k, $3M or $2 bn": "20 thousand dollars, 3 million dollars or 2 billion dollars",
    "between $5 and $10": "between 5 dollars and 10 dollars",
    "~5 parts cost $3.50": "about 5 parts cost 3.50 dollars",
    # the minus sign was left out: 5 degrees instead of minus 5
    "It is \u22125 °C outside.": "It is minus 5 degrees Celsius outside.",
    "-5 °C": "-5 degrees Celsius",
    "3 \u2212 2 = 1": "3 minus 2 equals 1",
    # a comma inside a number belongs to it: "one, five hundred files"
    "1,500 files, 2,000,000 lines": "1,500 files, 2,000,000 lines",
    "10\u201315 minutes, pages 3 \u2013 7": "10 to 15 minutes, pages 3 to 7",
    "3/4 of it": "3 slash 4 of it",
    "2*3*4 = 24": "2 times 3 times 4 equals 24",
    "<5 ms in >90% of cases": "less than 5 ms in more than 90 percent of cases",
    "$E = mc^2$": "E equals mc 2",
    "$a + b$ costs $5, $x$ nothing": "a plus b costs 5 dollars, x nothing",
    # names with lines in them, and brackets that are no HTML
    "turn_on_light is _very_ __good__": "turn on light is very good",
    "A List<String> is <b>fast</b><br>": "A List String is fast",
    "**bold**, *italic* and ***both***": "bold, italic and both",
    "one \u2014 two \u2013 three": "one, two, three",
    "It is 21 °C & 40% humid.": "It is 21 degrees Celsius and 40 percent humid.",
    "See [the guide](https://example.org/a) or https://example.org": "See the guide or link",
    "Version 2.0.1 is out \U0001f389": "Version 2.0.1 is out",
    "<think>hmm</think>Yes.": "Yes.",
    "<think>still thinking": "",
    # drawn by the web app, so named and not read
    "Look:\n" + CHART % '"Power in May"' + "\nLess.": "Look: Here is a chart: Power in May. Less.",
    "So:\n```mermaid\nflowchart TD\nA --> B\n```": "So: Here is a diagram.",
    # block after block: the page lost everything behind the second one until 2027-01-01
    CHART % '"One"' + "\n" + CHART % '"Two"' + "\nAll done.": "Here is a chart: One. Here is a chart: Two. All done.",
    "```js\na\n```\n" + CHART % '"After"' + "\nThe end.": "[Code block omitted.] Here is a chart: After. The end.",
    CHART % '"Before"' + "\n```py\nprint(1)\n```\nThe end.": "Here is a chart: Before. [Code block omitted.] The end.",
    # a title with escapes, none, or one that ends a sentence; another name; an end that is missing; no chart at all
    CHART % '"Ray\\u0027s \\"best\\" May"': 'Here is a chart: Ray\'s "best" May.',
    CHART % '"  "': "Here is a chart.",
    CHART % '"Is it warm?"': "Here is a chart: Is it warm?",
    "```mmd\ngraph TD\nA-->B\n```": "Here is a diagram.",
    "So:\n" + (CHART % '"Cut"').removesuffix("\n```"): "So: Here is a chart: Cut.",
    'So:\n```chart\n{"title": "Half", "labels": ["a"': "So: [Code block omitted.]",
    '```chart\n{"title": "No numbers"}\n```\nHm.': "[Code block omitted.] Hm.",
    '```chart\n{"title": "One is missing", "labels": ["a", "b"], "series": [{"values": [1]}]}\n```': "[Code block omitted.]",
    '```chart\n{"title": "No values", "labels": ["a"], "series": [1]}\n```': "[Code block omitted.]",
    # below an item of a list, and a table: "--- ---:" was read
    "1. Do this:\n   ```bash\n   ls\n   ```\n2. Then that.": "Do this: [Code block omitted.] Then that.",
    "| Room | Temp |\n|---|---:|\n| Bath | 23 °C |": "Room Temp Bath 23 degrees Celsius",
    "Write to ann@example.com or @bob.": "Write to ann at example.com or at bob.",       # "annat example.com"
}
LINES = {
    "You need:\n\n- milk\n- eggs\n3. bread": ["You need:", "milk", "eggs", "bread"],
    "You need:\r\n- milk\r\n- eggs": ["You need:", "milk", "eggs"],
    "Try:\r\n```js\r\nlet a;\r\n```\r\nDone.": ["Try:", "[Code block omitted.]", "Done."],
}
PAGE = r"""
const src = require("./web_app_source").appJsText();
const cut = src.slice(src.indexOf("function cleanForSpeech"), src.indexOf("\n// male voices by name"));
const api = new Function(cut + "\nreturn {cleanForSpeech, chunkText};")();
const [name, args] = JSON.parse(process.argv[1]);
process.stdout.write(JSON.stringify(args.map((a) => api[name](...a))));
"""


def page(name: str, *args: list) -> list:
    """The web app's own function, run in node, for each list of arguments."""
    r = subprocess.run(["node", "-e", PAGE, json.dumps([name, args])], capture_output=True, text=True, check=True,
                       cwd=ROOT / "tools")
    return json.loads(r.stdout)


def flat(text: str) -> str:
    """Spaces as the voice hears them: none before a comma, one elsewhere."""
    return re.sub(r" ,", ",", " ".join(text.split()))


class SpokenText(unittest.TestCase):
    def check(self, clean) -> None:
        for (written, heard), got in zip(SPOKEN.items(), clean(list(SPOKEN))):
            self.assertEqual(flat(got), heard, written)
        for (written, heard), got in zip(LINES.items(), clean(list(LINES))):
            self.assertEqual([flat(line) for line in got.splitlines() if line.strip()], heard, written)

    def test_the_server(self):
        self.check(lambda texts: [clean_for_speech(t) for t in texts])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_web_app(self):
        self.check(lambda texts: page("cleanForSpeech", *[[t] for t in texts]))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_server_cleans_the_web_app_s_text_again_without_harm(self):
        for written, once in zip(SPOKEN, page("cleanForSpeech", *[[t] for t in SPOKEN])):
            self.assertEqual(flat(clean_for_speech(once)), SPOKEN[written], written)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_something_without_a_gap_is_cut_too(self):
        long, sentence = page("chunkText", ["7" * 600, 240], ["A short one. " * 30, 240])
        self.assertEqual([len(c) for c in long], [240, 240, 120])
        self.assertEqual(" ".join(sentence), ("A short one. " * 30).strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
