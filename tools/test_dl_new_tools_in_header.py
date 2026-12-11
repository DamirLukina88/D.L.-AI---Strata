"""tools/test_dl_new_tools_in_header.py - DL_NEW_TOOLS_IN_HEADER (Qwen4, 2026-12-08): with DL_TOOLS_AT_END a tool turned
on mid-conversation joins the prompt's tool list at once instead of living only in its <new_tools> note.  Replayed on
live Qwen4 at the step after an enable, 12 times each: the note alone got the new tool called 9/12 (weather) and 4/12
(zagreb), the header 12/12 and 12/12.  No model, no network.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_new_tools_in_header.py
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


def tool(name, desc="does a thing"):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}}}


CORE = [tool("run_command"), tool("mcp")]
WEATHER = tool("weather__get_weather", "Weather.")
PUBCHEM = tool("pubchem__pubchem_lookup", "PubChem.")


def names(tools):
    return [t["function"]["name"] for t in tools]


class Requests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for mod in {dl_profile, dl_mcp.dl_profile, dl_cli.dl_profile}:
            p = mock.patch.object(mod, "profiles_dir", lambda d=d: d)
            p.start()
            self.addCleanup(p.stop)
        (d / "note-model.json").write_text(json.dumps({"settings": {"DL_TOOLS_AT_END": 1}}))
        (d / "head-model.json").write_text(json.dumps({"settings": {"DL_TOOLS_AT_END": 1,
                                                                    "DL_NEW_TOOLS_IN_HEADER": 1}}))
        (d / "plain-model.json").write_text(json.dumps({"settings": {"DL_NEW_TOOLS_IN_HEADER": 1}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DL_EFFORT_", "DL_MCP_", "DL_TOOLS_", "DL_NEW_"))}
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

    def conversation(self, model):
        dl_profile.use_model(model)
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "weather?"}]
        first = self.send(msgs, CORE)
        msgs += [{"role": "assistant", "content": "", "tool_calls": [
                     {"id": "c1", "type": "function", "function": {"name": "mcp", "arguments": "{}"}}]},
                 {"role": "tool", "tool_call_id": "c1", "content": "weather is on."}]
        second = self.send(msgs, [*CORE, WEATHER])
        return msgs, first, second

    def test_the_new_tool_joins_the_header_at_once(self):
        msgs, first, second = self.conversation("head-model")
        self.assertEqual(first["prompt_tools"], names(CORE))
        self.assertEqual(second["prompt_tools"], [*names(CORE), "weather__get_weather"])
        self.assertEqual(names(second["tools"]), [*names(CORE), "weather__get_weather"])
        # no note: the tool is in the header already, and a note would declare it a second time (2026-12-10)
        self.assertNotIn("<new_tools>", msgs[-1]["content"])
        self.assertEqual(msgs[0][dl_cli.TOOLS_LATE], {})
        # the next call keeps that header and shows nothing again
        msgs += [{"role": "assistant", "content": "Sunny."}, {"role": "user", "content": "and PubChem?"}]
        third = self.send(msgs, [*CORE, WEATHER])
        self.assertEqual(third["prompt_tools"], [*names(CORE), "weather__get_weather"])
        self.assertNotIn("<new_tools>", msgs[-1]["content"])
        # a second server later joins after the first
        fourth = self.send(msgs, [*CORE, WEATHER, PUBCHEM])
        self.assertEqual(fourth["prompt_tools"], [*names(CORE), "weather__get_weather", "pubchem__pubchem_lookup"])

    def test_a_server_on_from_the_start_is_declared_once(self):
        """The phone server, turned on by the app's origin before the first request (late_only): its tools are in the
        header and nowhere in the messages (2026-12-09: 12,954 tokens with them in both, about 9,400 without)."""
        dl_profile.use_model("head-model")
        msgs = [{"role": "system", "content": "s", "dl_frozen": True}, {"role": "user", "content": "play music"}]
        sent = []
        with mock.patch.object(dl_cli, "fit_context", return_value=False), \
                mock.patch.object(dl_cli, "stream_chat_turn", side_effect=lambda **k: sent.append(k) or {"ok": True}):
            dl_cli.chat_turn_in_context(msgs, "http://127.0.0.1:1", "", [*CORE, WEATHER],
                                        late_only={"weather__get_weather"})
        self.assertEqual(sent[0]["prompt_tools"], [*names(CORE), "weather__get_weather"])
        self.assertEqual(names(sent[0]["tools"]), [*names(CORE), "weather__get_weather"])
        self.assertEqual(msgs[-1]["content"], "play music")
        self.assertNotIn("weather__get_weather", json.dumps([m["content"] for m in msgs]))   # (dl_* keys are not sent)

    def test_without_the_setting_the_tool_stays_in_the_note(self):
        msgs, first, second = self.conversation("note-model")
        self.assertEqual(second["prompt_tools"], names(CORE))
        self.assertIn("weather__get_weather", names(second["tools"]))
        self.assertIn("weather__get_weather", msgs[0][dl_cli.TOOLS_LATE])
        self.assertIn("<new_tools>", msgs[-1]["content"])        # the note is still how the tool is shown

    def test_without_tools_at_end_nothing_changes(self):
        msgs, first, second = self.conversation("plain-model")
        self.assertIsNone(second.get("prompt_tools"))
        self.assertEqual(names(second["tools"]), [*names(CORE), "weather__get_weather"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
