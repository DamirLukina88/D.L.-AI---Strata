"""The Monitor's decode speed after one-token requests (upstream #8545: 3da252681, f9fe657af, c1fb2a037).

Ported from upstream's terminal/serve/test_speed_average.py. This web app has no run average on its cards (upstream's community
patch is not here), so only the parts that apply are kept: the Decode card and the state line ignore a last request of one token,
and renderTotals gives no decode rate when every request gave one token. The page's own code runs in a few lines of node."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent / "web"
MONITOR = WEB / "app-07-monitor.js"
NODE = shutil.which("node")


def run_node(source: str) -> object:
    done = subprocess.run([NODE, "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True)
    return json.loads(done.stdout)


def function_source(text: str, name: str) -> str:
    """One top-level function of a browser script, by its opening line to its closing brace in column 0."""
    start = text.index(f"function {name}(")
    end = text.index("\n}\n", start) + 3
    return text[start:end]


def cards_block(text: str) -> str:
    """The lines of renderMonitor that make the Decode and Prefill cards."""
    start = text.index("  // the eight cards")
    last_decode = next((line for line in text.splitlines() if line.startswith("  const lastDecode =")), "")
    return last_decode + "\n" + text[start:text.index('  spark("sp-speed"', start)]


@unittest.skipUnless(NODE, "node is needed to run the page's own code")
class MonitorTab(unittest.TestCase):
    """serve/web/app-07-monitor.js: the Decode card and renderTotals, run with stand-ins for the page's helpers."""

    def cards(self, live, last):
        block = cards_block(MONITOR.read_text(encoding="utf-8"))
        script = ("const calls = []; const setMetric = (...a) => calls.push(a); const fmt = (n, d = 0) => Number(n).toFixed(d);\n"
                  f"function run(live, last) {{\n{block}\n}}\nrun({json.dumps(live)}, {json.dumps(last)});\nconsole.log(JSON.stringify(calls));")
        calls = run_node(script)
        return {c[0]: (c[1], c[3]) for c in calls}

    def totals_line(self, totals):
        fn = function_source(MONITOR.read_text(encoding="utf-8"), "renderTotals")
        script = (f"const fmt = (n, d = 0) => Number(n).toFixed(d);\n{fn}\n"
                  f"console.log(JSON.stringify(renderTotals({json.dumps(totals)})));")
        return run_node(script)

    LAST = {"output_tokens": 100, "decode_tok_s": 50.5, "prompt_ms": 2000.0, "prompt_tokens": 1000, "reused": 0}

    def test_last_request_speed_is_shown(self):
        self.assertEqual(self.cards({"state": "idle"}, self.LAST)["speed"], ("50.5", "Decode last request"))

    def test_live_values_stay_live(self):
        self.assertEqual(self.cards({"state": "generating", "tok_s": 31.5, "prefill_tok_s_mean": 600}, self.LAST)["speed"], ("31.5", "Decode now"))

    def test_single_token_last_request_is_not_a_decode_sample(self):
        last = {**self.LAST, "output_tokens": 1, "decode_tok_s": 5000}
        self.assertEqual(self.cards({"state": "idle"}, last)["speed"], (None, "Decode"))

    def test_the_state_line_has_the_same_guard(self):
        text = MONITOR.read_text(encoding="utf-8")
        line = next(l for l in text.splitlines() if "detail = `last: " in l)
        self.assertIn("lastDecode != null", line)

    def test_a_run_of_one_token_requests_has_no_decode_rate(self):
        """#8545, seen live upstream on the Compact engine: one 1-token request read 6,666.7 t/s from the run totals (1 token in 0.15 ms of decode time)."""
        one = {"since": 0, "requests": 1, "prompt_tokens": 25, "reused": 0, "output_tokens": 1, "prompt_ms": 120.0, "decode_ms": 0.15}
        self.assertNotIn("written at", self.totals_line(one))
        two = {**one, "requests": 2, "output_tokens": 2, "decode_ms": 0.3}
        self.assertNotIn("written at", self.totals_line(two))
        real = {**one, "requests": 2, "output_tokens": 202, "decode_ms": 4000.0}
        self.assertIn("written at 50.5 tok/s", self.totals_line(real))


if __name__ == "__main__":
    unittest.main()
