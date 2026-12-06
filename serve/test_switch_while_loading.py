"""A model switch while a request is still loading the old model (2026-12-06): the engine is not alive() until it says
READY, so switch_model left the starting process alone, put the new engine in its place, and the old start finished in
the request's thread with nothing left to stop it.  It held 13 of 16 GiB, and every start of the new model then ended
with "out of memory".  Now the switch marks the old engine retired and stops its process, and neither its start nor
restart()'s retries start it again.

Run from the repo root: python -m pytest -q serve/test_switch_while_loading.py
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from serve import frontend, server  # noqa: E402
from serve.errors import EngineDied  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402
from serve.server import MockEngine, Service, StrataEngine  # noqa: E402
from serve.test_qwen4_switch import Configs, RoleTok, write  # noqa: E402


@unittest.skipIf(os.name == "nt", "a shell script stands in for the engine")
class SwitchWhileLoading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg = Configs(self.tmp)
        # the coder's engine: starts, never says READY (a load that takes a while)
        exe = write(self.tmp / "bin" / "strata", "#!/bin/sh\n# knows --tail-role-token\nexec sleep 30\n")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        for p in (mock.patch.object(server, "ROOT", self.tmp),
                  mock.patch("serve.service.load_tokenizer_from_path", lambda path: RoleTok()),
                  mock.patch.object(StrataEngine, "RESTART_RETRY_S", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(frontend.use_family, None)
        tok = RoleTok()
        self.svc = Service(MockEngine(tok, "ok", max_context=4096), tok,
                           ChatTemplate(self.tmp / "tok-coder" / "chat_template.jinja"), model_name="start")
        self.svc.switch_model("coder")                      # a lazy StrataEngine for the coder, not started
        self.spawned = []
        real = server.popen

        def popen(*a, **k):
            proc = real(*a, **k)
            self.spawned.append(proc)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            return proc
        p = mock.patch.object(server, "popen", side_effect=popen)
        p.start()
        self.addCleanup(p.stop)

    def test_a_switch_stops_the_old_model_that_is_still_loading(self):
        old = self.svc.engine
        errors = []

        def load():
            try:
                self.svc.load()
            except Exception as e:  # noqa: BLE001 - what the request saw
                errors.append(e)
        t = threading.Thread(target=load, daemon=True)
        t.start()
        for _ in range(500):
            if old.proc is not None:
                break
            time.sleep(0.01)
        self.assertIsNotNone(old.proc, "the load did not start the engine")
        proc = old.proc
        self.assertFalse(old.alive())                       # starting: not alive until READY

        out = self.svc.switch_model("qwen4-35b-a3b-compact")
        t.join(20)
        self.assertFalse(t.is_alive(), "the old model's load did not end")
        self.assertEqual(out["status"], "switched")
        self.assertIsNot(self.svc.engine, old)
        self.assertIsNotNone(proc.poll(), "the old model's process still runs after the switch")
        self.assertEqual(len(self.spawned), 1, "the old model was started again after the switch")
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], EngineDied)

    def test_a_retired_engine_is_not_started(self):
        old = self.svc.engine
        old.retired = True
        with self.assertRaises(EngineDied):
            old.restart()
        self.assertEqual(self.spawned, [])


if __name__ == "__main__":
    unittest.main()
