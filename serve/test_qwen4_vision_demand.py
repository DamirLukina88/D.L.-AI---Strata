"""Qwen4 pictures on demand (serve/qwen4_vision_demand.py): the server says it reads images when the config has
vision_on_demand, the first picture restarts the engine with --vision, and after idle_s without one the reader goes."""
import os
import tempfile
import threading
import types
import unittest
from pathlib import Path

from serve import qwen4_kind
from serve import qwen4_vision_demand as vd
from serve import service as service_mod
from serve.test_qwen4_pictures import fake_engine

BASE = ["--model", "/m/Compact.strata", "--max-ctx", "131072", "--kv", "int8"]


class FakeEngine:
    def __init__(self, exe, cfg, images=0, alive=True):
        self.q4s_engine = True
        self.cfg = cfg
        self.spawn = (str(exe), list(BASE), None, None, None, False, None)
        self.info = {"images": images}
        self._alive = alive
        self.unloads = 0

    def alive(self):
        return self._alive

    def unload(self):
        self.unloads += 1
        self._alive = False


class FakeSvc:
    def __init__(self, engine, lazy=True):
        self.engine = engine
        self.lazy = lazy
        self.fifo = threading.Lock()
        self.status_lock = threading.Lock()
        self.status = {"busy": False, "queued": 0}
        self.last_image_at = 0.0
        self.loads = 0
        self._q4_vision_idle_thread = object()          # no real thread in tests

    def loaded(self):
        return self.engine.alive()

    def ensure_loaded(self):
        self.loads += 1
        self.engine._alive = True
        self.engine.info = {"images": 1 if "--vision" in self.engine.spawn[1] else 0}


@unittest.skipIf(os.name == "nt", "the fake engine is a shell script")
class DemandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        qwen4_kind._FEATURES.clear()
        self.exe = fake_engine(Path(self.tmp.name), "features vision=1 mtp=1 serve=1 version=t")

    def tearDown(self):
        self.tmp.cleanup()

    def test_args_from_the_config(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/Vision.strata"})
        self.assertEqual(vd.demand_args(e), ["--vision", "/m/Vision.strata"])
        e = FakeEngine(self.exe, {"vision_on_demand": {"model": "/m/V.strata", "device": 0, "max_pixels": 1048576, "idle_s": 60}})
        self.assertEqual(vd.demand_args(e), ["--vision", "/m/V.strata", "--vision-device", "0", "--vision-max-pixels", "1048576"])
        self.assertEqual(vd.idle_s(e), 60.0)

    def test_nothing_without_the_setting_or_the_reader(self):
        self.assertIsNone(vd.demand_args(FakeEngine(self.exe, {})))
        coder = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"})
        coder.q4s_engine = False
        self.assertIsNone(vd.demand_args(coder))
        qwen4_kind._FEATURES.clear()
        old = fake_engine(Path(self.tmp.name), None, name="strata-q4-lite-old")
        self.assertIsNone(vd.demand_args(FakeEngine(old, {"vision_on_demand": "/m/V.strata"})))

    def test_without_vision_drops_the_flags_and_their_values(self):
        self.assertEqual(vd.without_vision(BASE + ["--vision", "/m/V", "--vision-device", "0"]), BASE)

    def test_first_picture_restarts_with_the_reader(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"})
        svc = FakeSvc(e)
        self.assertTrue(vd.turn_on(svc))
        self.assertEqual(e.spawn[1], BASE + ["--vision", "/m/V.strata"])
        self.assertEqual((e.unloads, svc.loads, e.info["images"]), (1, 1, 1))
        self.assertFalse(vd.turn_on(svc))                  # already on: no second restart
        self.assertEqual(svc.loads, 1)

    def test_an_unloaded_engine_just_loads_with_the_reader(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"}, alive=False)
        svc = FakeSvc(e)
        vd.turn_on(svc)
        self.assertEqual((e.unloads, svc.loads), (0, 1))

    def test_idle_down(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"})
        svc = FakeSvc(e)
        vd.turn_on(svc)
        svc.last_image_at = 1000.0
        self.assertEqual(vd.idle_down(svc, now=1000.0 + 599), "busy")      # a picture less than 10 min ago
        with svc.fifo:
            self.assertEqual(vd.idle_down(svc, now=1000.0 + 601), "busy")  # a request holds the turn
        svc.status["queued"] = 1
        self.assertEqual(vd.idle_down(svc, now=1000.0 + 601), "busy")      # one is waiting
        svc.status["queued"] = 0
        self.assertEqual(vd.idle_down(svc, now=1000.0 + 601), "down")
        self.assertEqual(e.spawn[1], BASE)
        self.assertTrue(svc.loaded())                                      # lazy too: started again without the reader
        self.assertEqual((e.unloads, svc.loads, e.info["images"]), (2, 2, 0))
        self.assertEqual(vd.idle_down(svc, now=1000.0 + 9999), "nothing")

    def test_idle_down_leaves_an_unloaded_engine_unloaded(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"})
        svc = FakeSvc(e)
        vd.turn_on(svc)
        e._alive = False                                                   # unloaded meanwhile (idle_unload_s)
        self.assertEqual(vd.idle_down(svc, now=10 ** 10), "down")
        self.assertEqual(e.spawn[1], BASE)
        self.assertFalse(svc.loaded())                                     # the next request loads it without the reader
        self.assertEqual(svc.loads, 1)

    def test_idle_down_reloads_a_config_that_is_not_lazy(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"})
        svc = FakeSvc(e, lazy=False)
        vd.turn_on(svc)
        self.assertEqual(vd.idle_down(svc, now=10 ** 10), "down")
        self.assertTrue(svc.loaded())
        self.assertEqual(e.info["images"], 0)

    def test_a_restart_keeps_the_run_config(self):
        # the server's reload of an unloaded engine is restart(): __init__ again from engine.spawn.  It used to leave
        # cfg out, so vision_on_demand was gone and the first picture after a reload got the refusal (GPU test 2026-12-07)
        from serve.engine import StrataEngine
        e = StrataEngine.__new__(StrataEngine)
        e.cfg = {"vision_on_demand": "/m/V.strata"}
        e.spawn = (str(self.exe), list(BASE), None, None, None, False, None)
        e.info, e.proc, e.retired = {}, None, False
        seen = {}

        def init(*a, **k):
            seen.update(k)
        e.close = lambda: None
        e.__init__ = init
        try:
            e.restart(tries=1)
        finally:
            del e.__init__
        self.assertEqual(seen.get("cfg"), {"vision_on_demand": "/m/V.strata"})

    def test_the_server_says_it_reads_images(self):
        e = FakeEngine(self.exe, {"vision_on_demand": "/m/V.strata"})
        s = types.SimpleNamespace(vision=None, hy4=False, inkling=False, engine=e)
        self.assertTrue(service_mod.Service.has_vision(s))
        e.cfg = {}
        self.assertFalse(service_mod.Service.has_vision(s))



IMG = {"type": "image", "source": "/tmp/a.png"}


class AnsweredPicturesTest(unittest.TestCase):
    def convo(self):
        return [{"role": "system", "content": "s"},
                {"role": "user", "content": [{"type": "text", "text": "what is this?"}, IMG]},
                {"role": "assistant", "content": "a red circle"},
                {"role": "user", "content": [{"type": "text", "text": "and this?"}, dict(IMG, source="/tmp/b.png")]}]

    def test_answered_pictures_become_the_note_and_the_newest_stays(self):
        msgs = self.convo()
        out, n = vd.note_answered_pictures(msgs)
        self.assertEqual(n, 1)
        self.assertEqual(out[1]["content"], [{"type": "text", "text": "what is this?"}, {"type": "text", "text": vd.ANSWERED_NOTE}])
        self.assertEqual(out[3]["content"][1]["source"], "/tmp/b.png")
        self.assertEqual(msgs[1]["content"][1], IMG)                    # the caller's messages are not changed

    def test_a_picture_from_a_tool_this_round_is_sent(self):
        msgs = [{"role": "user", "content": "look at the screenshot"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
                {"role": "tool", "content": [IMG]}]
        self.assertEqual(vd.note_answered_pictures(msgs)[1], 0)
        msgs.append({"role": "assistant", "content": "it shows a login page"})
        msgs.append({"role": "user", "content": "thanks"})
        out, n = vd.note_answered_pictures(msgs)
        self.assertEqual((n, out[2]["content"][0]["type"]), (1, "text"))

    def test_only_with_the_setting_on_qwen4(self):
        e = types.SimpleNamespace(q4s_engine=True, cfg={"answered_pictures": "note"})
        self.assertTrue(vd.notes_answered(e))
        self.assertFalse(vd.notes_answered(types.SimpleNamespace(q4s_engine=True, cfg={})))
        self.assertFalse(vd.notes_answered(types.SimpleNamespace(q4s_engine=False, cfg={"answered_pictures": "note"})))

if __name__ == "__main__":
    unittest.main()
