"""The web app's model menu (Service.available_models / switch_model) with Qwen4-35B-A3B next to the coder: a switch runs the new model with
its own config's settings (sampling, family, thinking level, effort position, loop recovery, Chat settings), a switch back gives the coder
its own again, and Qwen4's strata-q4-lite gets its own start and request keys (serve/qwen4_kind.py).  No engine runs: the configs are lazy,
so a switch only builds the engine object.

Run from the repo root: python -m pytest -q serve/test_qwen4_switch.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from serve import frontend, qwen4_kind, server  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402
from serve.server import ByteTokenizer, MockEngine, Service, StrataEngine  # noqa: E402


class RoleTok(ByteTokenizer):
    """A byte tokenizer in which "system" is one token, as in the real ones (effort_end_args writes its id as --tail-role-token)."""

    def encode(self, text, *a, **k):
        return [42] if text == "system" else super().encode(text, *a, **k)


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


class Configs:
    """A repo root with the coder's config and Qwen4's, as the live one has them (paths in a temp folder)."""

    def __init__(self, tmp: Path):
        m = tmp / "models"
        for name in ("coder.native", "m.strata", "p.gguf", "mtp.strata"):
            write(m / name, "x")
        coder_exe = write(tmp / "bin" / "strata", "#!/bin/sh\n# knows --tail-role-token\n")
        q4_exe = write(tmp / "bin" / "strata-q4-lite", "#!/bin/sh\n")
        write(tmp / "tok-coder" / "chat_template.jinja", (ROOT / "serve" / "chat_template.jinja").read_text(encoding="utf-8"))
        write(tmp / "tok-qwen4" / "chat_template.jinja", (ROOT / "tests" / "data" / "qwen4" / "chat_template.jinja").read_text(encoding="utf-8"))
        self.models = m
        self.coder = {"model_name": "coder", "display_name": "Coder", "exe": str(coder_exe),
                      "args": ["--native", str(m / "coder.native"), "--max-context", "65536"], "tokenizer": str(tmp / "tok-coder"),
                      "lazy_load": True, "effort_position": "end", "sampling": {"temperature": 0.6, "top_p": 0.95, "top_k": 20},
                      "reasoning_loop_recovery": "recover", "idle_unload_s": 100}
        self.qwen4 = {"model_name": "qwen4-35b-a3b-compact", "display_name": "Qwen4-35B-A3B Compact", "arch": "qwen4exp_q4_lite", "exe": str(q4_exe),
                      "args": ["--model", str(m / "m.strata"), "--ple-gguf", str(m / "p.gguf"), "--max-ctx", "65536", "--kv", "int8", "--elastic", "kv"],
                      "qwen4_mtp": str(m / "mtp.strata"), "qwen4_mtp_mode": "auto", "tokenizer": str(tmp / "tok-qwen4"), "lazy_load": True,
                      "reasoning_effort": "high", "reasoning_loop_recovery": False, "idle_unload_s": 200}
        write(tmp / "strata-coder.json", self.coder)
        write(tmp / "strata-qwen4.json", self.qwen4)
        write(tmp / "strata-coder.shared-settings.json", {"temperature": 0.5, "reasoning_effort": "medium"})
        write(tmp / "strata-bench.shared-settings.json", {"temperature": 0.1})      # Chat settings with no config of their own: not a model


class SwitchModel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg = Configs(self.tmp)
        for p in (mock.patch.object(server, "ROOT", self.tmp),
                  mock.patch("serve.service.load_tokenizer_from_path", lambda path: RoleTok()),
                  mock.patch("serve.service.time.sleep")):          # switch_model waits 2 s for the old engine's memory
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(frontend.use_family, None)                   # the module state of frontend, back to Flash-Next's
        tok = RoleTok()
        self.svc = Service(MockEngine(tok, "ok", max_context=4096), tok, ChatTemplate(self.tmp / "tok-coder" / "chat_template.jinja"),
                           model_name="coder", sampling_defaults=server.sampling_defaults_from_config(self.cfg.coder))
        self.svc.adopt_config_settings(self.svc.config_settings(self.cfg.coder, self.tmp / "strata-coder.json"))   # as main() does at the start
        self.svc.effort_end = True

    def test_the_menu_lists_the_engine_configs_only(self):
        self.assertEqual({m["id"] for m in self.svc.available_models()}, {"coder", "qwen4-35b-a3b-compact"})

    def test_a_switch_to_qwen4_runs_it_with_its_own_settings(self):
        out = self.svc.switch_model("qwen4-35b-a3b-compact")
        self.assertEqual(out["status"], "switched")
        svc, eng, m = self.svc, self.svc.engine, self.cfg.models
        self.assertIs(eng.q4s_engine, True)
        self.assertEqual(eng.spawn[1], ["--model", str(m / "m.strata"), "--ple-gguf", str(m / "p.gguf"), "--max-ctx", "65536", "--kv", "int8",
                                        "--elastic", "kv", "--mtp", str(m / "mtp.strata"), "--spec", "2"])
        self.assertEqual(eng.model_path, str(m / "m.strata"))       # the page-cache drop at exit and the start wait read it
        self.assertEqual(eng.max_context, 65536)                     # --max-ctx, before the engine says READY
        self.assertEqual(svc.family, "qwen4")
        self.assertTrue({248046, 248044} <= svc.stop_ids)
        self.assertEqual(svc.sampling_defaults, {})                   # no "sampling" block: the model card's (config.MODEL_CARD_SAMPLING)
        self.assertEqual(svc.model_arch, "qwen4exp_q4_lite")
        self.assertEqual(server.model_card_sampling(svc.model_arch, True), {"temperature": 1.0, "top_p": 0.95, "top_k": 20})
        self.assertEqual(svc.config_effort, "high")
        self.assertIs(svc.effort_end, False)                          # the level stays where Qwen4's template writes it
        self.assertIs(svc.reasoning_loop_recovery, False)
        self.assertEqual(svc.shared, {})                              # the coder's Chat settings stay the coder's
        self.assertEqual(Path(svc.shared_path).name, "strata-qwen4.shared-settings.json")
        self.assertEqual(svc.idle_unload_s, 200)
        self.assertEqual(frontend.effort_kwargs("medium"), {"reasoning_effort": "high"})     # Qwen4's words: its template raises on medium
        self.assertEqual(frontend.effort_kwargs("max"), {"reasoning_effort": "xhigh"})

    def test_switching_back_gives_the_coder_its_settings_again(self):
        self.svc.switch_model("qwen4-35b-a3b-compact")
        self.svc.switch_model("coder")
        svc, eng = self.svc, self.svc.engine
        self.assertIs(eng.q4s_engine, False)
        self.assertEqual(eng.spawn[1][-2:], ["--tail-role-token", "42"])      # effort at the end (#458): a switch back lost it before
        self.assertIs(svc.effort_end, True)
        self.assertIsNone(svc.family)
        self.assertFalse({248046, 248044} & svc.stop_ids)
        self.assertEqual(svc.sampling_defaults, {"temperature": 0.6, "top_p": 0.95, "top_k": 20})
        self.assertEqual(svc.model_arch, "qwen4exp")
        self.assertEqual(server.model_card_sampling(svc.model_arch, True), {})    # no card for Flash-Next here: its config's sampling
        self.assertEqual(svc.reasoning_loop_recovery, "recover")
        self.assertEqual(svc.shared, {"temperature": 0.5, "reasoning_effort": "medium"})
        self.assertIsNone(svc.config_effort)
        self.assertEqual(svc.idle_unload_s, 100)
        self.assertEqual(frontend.effort_kwargs("high"), {"reasoning_effort": "xhigh"})  # Flash-Next's words again

    def test_a_bad_setting_is_refused_before_the_old_model_is_unloaded(self):
        write(self.tmp / "strata-qwen4.json", dict(self.cfg.qwen4, reasoning_loop_recovery="sometimes"))
        before = self.svc.engine
        with self.assertRaises(ValueError):
            self.svc.switch_model("qwen4-35b-a3b-compact")
        self.assertIs(self.svc.engine, before)
        self.assertEqual(self.svc.model, "coder")
        self.assertEqual(self.svc.reasoning_loop_recovery, "recover")

    def test_a_missing_model_file_is_refused_before_the_old_model_is_unloaded(self):
        (self.cfg.models / "m.strata").unlink()
        before = self.svc.engine
        with self.assertRaises(FileNotFoundError):
            self.svc.switch_model("qwen4-35b-a3b-compact")
        self.assertIs(self.svc.engine, before)


class Qwen4Start(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.m = Path(tmp.name)
        for name in ("m.strata", "p.gguf", "mtp.strata"):
            write(self.m / name, "x")

    def cfg(self, **extra):
        return {"exe": "/x/strata-q4-lite", "arch": "qwen4exp_q4_lite", "qwen4_mtp": str(self.m / "mtp.strata"),
                "args": ["--model", str(self.m / "m.strata"), "--ple-gguf", str(self.m / "p.gguf"), "--max-ctx", "65536"], **extra}

    def test_only_the_flags_the_engine_takes_and_the_draft_layer(self):
        cfg = self.cfg()
        cfg["args"] += ["--threads", "6", "--pool-workers", "4", "--parallel", "4", "--kv", "int8"]
        with mock.patch("builtins.print") as said:
            args = qwen4_kind.strata_engine_args(cfg)
        self.assertEqual(args, ["--model", str(self.m / "m.strata"), "--ple-gguf", str(self.m / "p.gguf"), "--max-ctx", "65536", "--kv", "int8",
                                "--mtp", str(self.m / "mtp.strata"), "--spec", "2"])
        self.assertIn("--parallel, --pool-workers", " ".join(str(c) for c in said.call_args_list))   # --threads: accepted and ignored by the engine, left out quietly

    def test_the_checkpoint_flags_reach_the_engine(self):
        cfg = self.cfg(qwen4_mtp_mode="off")
        ckpt = ["--prompt-cache", "64", "--ckpt-ram-mib", "1024", "--prompt-cache-every", "4096", "--ckpt-dir", str(self.m / "ckpt"),
                "--ckpt-disk-mib", "8192", "--ckpt-disk-idle-ms", "2000", "--ckpt-disk-min", "1024"]
        cfg["args"] += ckpt
        with mock.patch("builtins.print") as said:
            args = qwen4_kind.strata_engine_args(cfg)
        self.assertEqual(args[-len(ckpt):], ckpt)                                     # with their values, none left out
        said.assert_not_called()

    def test_the_draft_layer_off_or_missing(self):
        self.assertNotIn("--mtp", qwen4_kind.strata_engine_args(self.cfg(qwen4_mtp_mode="off")))
        args = self.cfg(qwen4_mtp_mode="off")
        args["args"] += ["--mtp", "x.strata", "--spec", "3"]
        self.assertNotIn("--spec", qwen4_kind.strata_engine_args(args))               # off wins over an --mtp of the arguments
        with mock.patch("builtins.print"):
            self.assertNotIn("--mtp", qwen4_kind.strata_engine_args(self.cfg(qwen4_mtp=str(self.m / "gone.strata"))))

    def test_the_dispatch_and_no_effort_at_the_end(self):
        cfg = self.cfg(effort_position="end")
        self.assertEqual(server.engine_args(cfg, cfg["exe"]), qwen4_kind.strata_engine_args(cfg))
        self.assertIsNone(server.effort_end_args(cfg, cfg["exe"], RoleTok()))
        self.assertFalse(qwen4_kind.is_strata_build({"exe": "/x/strata", "args": []}))

    def test_a_qwen4_request_carries_only_the_engine_keys(self):
        keys = StrataEngine.sampling_keys({"temperature": 1.0, "top_k": 100, "presence_penalty": 1.5, "seed": 3, "experimental_speed_projection": True,
                                           "strata_tune": {"x": 1}}, q4s=True)
        self.assertEqual(keys, " temperature=1.0 top_k=64 penalty_present=1.5 penalty_last_n=64 seed=3")

    def test_the_config_effort_words(self):
        svc = object.__new__(Service)
        svc.reasoning_budget_tokens = 0
        self.assertEqual(Service.config_settings(svc, self.cfg(effort="x-high"))["config_effort"], "xhigh")    # upstream's `effort` key
        self.assertEqual(Service.config_settings(svc, self.cfg(effort="off"))["config_effort"], "none")
        self.assertEqual(Service.config_settings(svc, self.cfg(reasoning_effort="xhigh"))["config_effort"], "xhigh")
        with self.assertRaises(ValueError):
            Service.config_settings(svc, {"reasoning_effort": "xhigh"})                    # Flash-Next's config words: none, low, medium, high
        with self.assertRaises(ValueError):
            Service.config_settings(svc, {"reasoning_budget_tokens": "lots"})


if __name__ == "__main__":
    unittest.main()
