"""The rule that tells Ray about the two blocks the web app draws (tools/dl_prompt.py CHART_RULE)."""
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

import dl_prompt


class ChartRule(unittest.TestCase):
    def test_in_the_prompt_and_out_with_the_switch(self):
        with mock.patch.dict(os.environ, {"DL_CHARTS": "1"}):
            self.assertIn(dl_prompt.CHART_RULE, dl_prompt.build_dl_system_prompt(Path("/tmp")))
        with mock.patch.dict(os.environ, {"DL_CHARTS": "0"}):
            self.assertNotIn("```chart", dl_prompt.build_dl_system_prompt(Path("/tmp")))

    def test_its_example_is_json_the_page_can_draw(self):
        example = json.loads(re.search(r"this JSON: (\{.*?\"total\": true\})", dl_prompt.CHART_RULE)[1])
        self.assertEqual(len(example["labels"]), len(example["series"][0]["values"]))


if __name__ == "__main__":
    unittest.main()
