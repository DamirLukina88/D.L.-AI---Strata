"""Qwen4-35B-A3B pictures on strata-q4-lite (the port of upstream main 209be8e61): `--vision` reaches the engine only when it says vision=1 to `--features`,
a request's pictures are `image=<path>` keys after the sampling keys, and the server says it reads images only when the engine started with its reader (INFO images=1)."""
import os
import stat
import tempfile
import types
import unittest
from pathlib import Path

from serve import engine as engine_mod
from serve import qwen4_kind
from serve import service as service_mod


def fake_engine(folder: Path, features_line: str | None, name: str = "strata-q4-lite") -> Path:
    """A program that answers `--features` with `features_line` (exit 2 when None, as an engine older than the question)."""
    exe = folder / name
    body = f'echo "{features_line}"; exit 0' if features_line is not None else "exit 2"
    exe.write_text(f'#!/bin/sh\nif [ "$1" = "--features" ]; then {body}; fi\nexit 2\n', encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


@unittest.skipIf(os.name == "nt", "the fake engine is a shell script")
class StartFlagsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        qwen4_kind._FEATURES.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, exe, *extra):
        return {"arch": qwen4_kind.ARCH, "exe": str(exe),
                "args": ["--model", "/m/Compact.strata", "--ple-gguf", "/m/PLE.gguf", "--max-ctx", "8192", *extra]}

    def test_parse_features(self):
        self.assertEqual(qwen4_kind.parse_features("noise\nfeatures vision=1 mtp=1 serve=1 version=x\n"),
                         {"vision": "1", "mtp": "1", "serve": "1", "version": "x"})
        self.assertEqual(qwen4_kind.parse_features("usage: ..."), {})

    def test_vision_passes_when_the_engine_reads_pictures(self):
        exe = fake_engine(self.dir, "features vision=1 mtp=1 loop=1 parallel=1 serve=1 version=t")
        args = qwen4_kind.strata_engine_args(self.cfg(exe, "--vision", "/m/Vision.strata", "--vision-max-pixels", "1048576"), str(exe), announce=False)
        self.assertEqual(args[args.index("--vision") + 1], "/m/Vision.strata")
        self.assertEqual(args[args.index("--vision-max-pixels") + 1], "1048576")

    def test_vision_is_left_out_of_an_engine_without_the_reader(self):
        for line in ("features vision=0 mtp=1", None):            # says no; an older engine that does not know --features
            qwen4_kind._FEATURES.clear()
            exe = fake_engine(self.dir, line)
            args = qwen4_kind.strata_engine_args(self.cfg(exe, "--vision", "/m/Vision.strata", "--kv", "int8"), str(exe), announce=False)
            self.assertNotIn("--vision", args)
            self.assertNotIn("/m/Vision.strata", args)            # its value goes with it
            self.assertEqual(args[args.index("--kv") + 1], "int8")

    def test_the_note_is_said_once_per_start(self):
        exe = fake_engine(self.dir, None)
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            qwen4_kind.strata_engine_args(self.cfg(exe, "--vision", "/m/Vision.strata"), str(exe))
        self.assertEqual(out.getvalue().count(qwen4_kind.NO_IMAGES_NOTE), 1)

    def test_features_is_asked_once_per_program(self):
        exe = fake_engine(self.dir, "features vision=1")
        self.assertTrue(qwen4_kind.engine_reads_pictures(str(exe)))
        exe.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")   # same program file as far as the cache knows only if size and time match: rewrite changes them
        os.utime(exe, ns=(0, 0))
        self.assertFalse(qwen4_kind.engine_reads_pictures(str(exe)))


class KeysTest(unittest.TestCase):
    def test_pictures_follow_the_sampling_keys(self):
        keys = engine_mod.StrataEngine.sampling_keys({"temperature": 0.7, "strata_hy4_images": ["/t/a b.png", "/t/100%.jpg"]}, q4s=True)
        self.assertEqual(keys, " temperature=0.7 image=/t/a%20b.png image=/t/100%25.jpg")

    def test_no_pictures_no_image_key(self):
        self.assertNotIn("image=", engine_mod.StrataEngine.sampling_keys({"temperature": 0.7}, q4s=True))


class PromptTokensTest(unittest.TestCase):
    def test_a_picture_request_counts_the_rows_the_engine_read(self):
        # one <|image_pad|> in the server's ids; the engine expanded it to 260 rows and says 293 in DONE
        self.assertEqual(qwen4_kind.picture_prompt_tokens(34, {"prompt_tokens": 293}, {"strata_hy4_images": ["/t/a.png"]}), 293)

    def test_other_requests_keep_the_servers_count(self):
        self.assertEqual(qwen4_kind.picture_prompt_tokens(34, {"prompt_tokens": 293}, {"temperature": 0.7}), 34)
        self.assertEqual(qwen4_kind.picture_prompt_tokens(34, {"prompt_tokens": 293}, None), 34)

    def test_never_less_than_the_servers_count(self):
        self.assertEqual(qwen4_kind.picture_prompt_tokens(34, {}, {"strata_hy4_images": ["/t/a.png"]}), 34)
        self.assertEqual(qwen4_kind.picture_prompt_tokens(34, {"prompt_tokens": "x"}, {"strata_hy4_images": ["/t/a.png"]}), 34)


class HasVisionTest(unittest.TestCase):
    def svc(self, info, q4s=True):
        s = types.SimpleNamespace(vision=None, hy4=False, inkling=False,
                                  engine=types.SimpleNamespace(info=info, q4s_engine=q4s))
        return service_mod.Service.has_vision(s)

    def test_only_an_engine_started_with_its_reader(self):
        self.assertTrue(self.svc({"images": 1}))
        self.assertFalse(self.svc({"images": 0}))
        self.assertFalse(self.svc({}))
        self.assertFalse(self.svc({"images": 1}, q4s=False))


if __name__ == "__main__":
    unittest.main()
