"""serve/model_pick.py: the menu's model pick survives a restart only with STRATA_REMEMBER_MODEL=1."""
import json
import os
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from serve import model_pick


def model_cfg(folder: Path, name: str) -> Path:
    p = folder / name
    p.write_text(json.dumps({"exe": "engine/strata", "args": ["--native", "x"]}), encoding="utf-8")
    return p


class ModelPickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "strata"
        self.root.mkdir()
        self.coder = model_cfg(self.root, "strata-coder.json")
        self.qwen4 = model_cfg(self.root, "strata-qwen4.json")
        self.env = {"XDG_STATE_HOME": str(Path(self.tmp.name) / "state"), model_pick.ENV: "1"}
        self.svc = types.SimpleNamespace(available_models=lambda: [
            {"id": "coder", "config": "strata-coder.json"}, {"id": "qwen4", "config": "strata-qwen4.json"}])

    def tearDown(self):
        self.tmp.cleanup()

    def start(self, env=None):
        with mock.patch.dict(os.environ, env or self.env), redirect_stdout(StringIO()) as out:
            return model_pick.at_start(str(self.coder)), out.getvalue()

    def switch(self, model, env=None):
        with mock.patch.dict(os.environ, env or self.env):
            model_pick.remember(self.svc, {"status": "switched", "model": model})

    def test_nothing_saved_starts_with_the_command_line(self):
        self.assertEqual(self.start()[0], str(self.coder))

    def test_a_switch_is_kept_for_the_next_start(self):
        self.switch("qwen4")
        config, said = self.start()
        self.assertEqual(config, str(self.qwen4))
        self.assertIn("picked last in the menu: strata-qwen4.json", said)
        self.switch("coder")
        self.assertEqual(self.start()[0], str(self.coder))

    def test_off_without_the_variable(self):
        off = {**self.env, model_pick.ENV: ""}
        self.switch("qwen4", off)
        self.assertFalse((Path(self.env["XDG_STATE_HOME"]) / "strata" / "last-model.json").exists())
        self.switch("qwen4")
        self.assertEqual(self.start(off)[0], str(self.coder))      # saved, but not read without it

    def test_a_config_that_is_gone_or_not_a_model(self):
        self.switch("qwen4")
        self.qwen4.unlink()
        config, said = self.start()
        self.assertEqual(config, str(self.coder))
        self.assertIn("not there any more", said)
        self.qwen4.write_text("{}", encoding="utf-8")
        self.assertEqual(self.start()[0], str(self.coder))

    def test_a_saved_path_outside_the_folder_is_ignored(self):
        f = Path(self.env["XDG_STATE_HOME"]) / "strata" / "last-model.json"
        f.parent.mkdir(parents=True)
        for bad in ("../strata-qwen4.json", str(self.qwen4), "", 7):
            f.write_text(json.dumps({"config": bad}), encoding="utf-8")
            self.assertEqual(self.start()[0], str(self.coder))
        f.write_text("not json", encoding="utf-8")
        self.assertEqual(self.start()[0], str(self.coder))

    def test_an_unknown_model_or_a_failed_switch_saves_nothing(self):
        self.switch("nope")
        with mock.patch.dict(os.environ, self.env):
            model_pick.remember(self.svc, None)
            model_pick.remember(self.svc, {"error": "x"})
        self.assertFalse((Path(self.env["XDG_STATE_HOME"]) / "strata" / "last-model.json").exists())


if __name__ == "__main__":
    unittest.main()
