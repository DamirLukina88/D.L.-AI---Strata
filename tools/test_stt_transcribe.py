"""tools/test_stt_transcribe.py - Unit tests for local Whisper speech transcription.

Tests:
1. get_stt_status() model detection and capabilities
2. clean_transcript() log & timestamp stripping
3. transcribe_audio() WAV audio transcription
4. transcribe_audio() WebM Opus transcoding and transcription
5. Error handling for empty/corrupt audio
6. The names hint whisper-cli gets
7. TinyASR for English and Croatian, Whisper for the rest and when it fails (serve/tinyasr.py)
8. Live text while speaking (serve/stt_live.py)
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import wave
import base64
import io
import json
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from serve import stt_live, tinyasr, transcribe
from serve.transcribe import (
    clean_transcript,
    get_default_model_path,
    get_stt_status,
    transcribe_audio,
    TranscriptionError,
)


class TestSTTTranscribe(unittest.TestCase):

    def test_clean_transcript_timestamps_and_logs(self):
        raw = (
            "read_audio_data: audio loaded\n"
            "whisper_init_state: kv size = 128 MB\n"
            "[00:00:00.000 --> 00:00:02.000]   Hello world!\n"
            "[00:00:02.000 --> 00:00:04.500]   This is Strata.\n"
        )
        cleaned = clean_transcript(raw)
        self.assertEqual(cleaned, "Hello world! This is Strata.")

    def test_clean_transcript_empty(self):
        self.assertEqual(clean_transcript(""), "")
        self.assertEqual(clean_transcript("   \n\n  "), "")

    def test_stt_status(self):
        status = get_stt_status()
        self.assertIsInstance(status, dict)
        self.assertIn("available", status)
        self.assertIn("engine", status)
        self.assertIn("model", status)
        self.assertIn("ffmpeg", status)
        self.assertTrue(status["ffmpeg"], "ffmpeg should be available on the system")
        if status["available"]:
            self.assertIsNotNone(status["model"])
            self.assertEqual(status["engine"], "whisper-cli")

    def test_transcribe_empty_bytes(self):
        res = transcribe_audio(b"")
        self.assertEqual(res, "")

    def test_transcribe_synthetic_speech_wav(self):
        # Synthesize audio with Piper if model exists
        piper_model = os.path.expanduser("~/.local/share/piper/voices/en_US-lessac-medium.onnx")
        if not os.path.isfile(piper_model):
            self.skipTest("Piper voice model not found for synthetic speech test")

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name

        try:
            phrase = "Hello world from Strata speech recognition."
            proc = subprocess.run(
                ["piper", "--model", piper_model, "--output_file", wav_path],
                input=phrase,
                text=True,
                capture_output=True,
            )
            self.assertEqual(proc.returncode, 0, f"Piper failed: {proc.stderr}")

            with open(wav_path, "rb") as f:
                wav_bytes = f.read()

            result = transcribe_audio(wav_bytes, language="en")
            self.assertTrue(len(result) > 0, "Expected non-empty transcript")
            # Case-insensitive check of core words
            lower = result.lower()
            self.assertTrue("hello" in lower or "world" in lower or "strata" in lower, f"Unexpected transcript: {result}")
        finally:
            if os.path.exists(wav_path):
                os.unlink(wav_path)

    def test_transcribe_synthetic_speech_webm(self):
        piper_model = os.path.expanduser("~/.local/share/piper/voices/en_US-lessac-medium.onnx")
        if not os.path.isfile(piper_model):
            self.skipTest("Piper voice model not found for synthetic speech test")

        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = os.path.join(tmpdir, "in.wav")
            webm_path = os.path.join(tmpdir, "out.webm")

            phrase = "Testing speech to text."
            proc = subprocess.run(
                ["piper", "--model", piper_model, "--output_file", wav_path],
                input=phrase,
                text=True,
                capture_output=True,
            )
            self.assertEqual(proc.returncode, 0)

            # Transcode to WebM Opus
            ff_proc = subprocess.run(
                ["ffmpeg", "-y", "-i", wav_path, "-c:a", "libopus", webm_path],
                capture_output=True,
            )
            self.assertEqual(ff_proc.returncode, 0)

            with open(webm_path, "rb") as f:
                webm_bytes = f.read()

            result = transcribe_audio(webm_bytes, language="en-US")
            self.assertTrue(len(result) > 0, "Expected non-empty transcript")
            lower = result.lower()
            self.assertTrue("speech" in lower or "testing" in lower or "text" in lower, f"Unexpected transcript: {result}")


class NamesHint(unittest.TestCase):
    """What whisper-cli is started with; no model or audio needed."""

    def prompt(self, hint: str | None = None, **kw) -> str | None:
        env = {k: v for k, v in os.environ.items() if k != "STRATA_STT_HINT"}
        if hint is not None:
            env["STRATA_STT_HINT"] = hint
        done = subprocess.CompletedProcess([], 0, "hello", b"")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(transcribe.shutil, "which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(tinyasr, "languages", return_value=[]), \
                mock.patch.object(transcribe, "get_default_model_path", return_value="/m/ggml-base.bin"), \
                mock.patch.object(transcribe.subprocess, "run", return_value=done) as run:
            self.assertEqual(transcribe_audio(b"x", **kw), "hello")
        cmd = run.call_args_list[-1].args[0]
        self.assertEqual(cmd[0], "/usr/bin/whisper-cli")
        return cmd[cmd.index("--prompt") + 1] if "--prompt" in cmd else None

    def test_english_and_no_language_get_the_names(self):
        for lang in ("en", "en-US", "en_GB", None, "", "auto"):
            self.assertEqual(self.prompt(language=lang), transcribe.NAMES_HINT, lang)

    def test_another_language_gets_no_hint(self):
        for lang in ("hr", "hr-HR", "de"):
            self.assertIsNone(self.prompt(language=lang), lang)

    def test_a_request_s_own_prompt_wins(self):
        self.assertEqual(self.prompt(language="en", prompt="Warp drive."), "Warp drive.")
        self.assertEqual(self.prompt(language="hr", prompt="Dobar dan."), "Dobar dan.")

    def test_the_setting_replaces_the_list_or_turns_it_off(self):
        self.assertEqual(self.prompt(hint="Bosch, Knipex.", language="en"), "Bosch, Knipex.")
        self.assertIsNone(self.prompt(hint="", language="en"))


class TinyAsr(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("STRATA_")}
        patch = mock.patch.dict(os.environ, {**env, "STRATA_TINYASR_DIR": str(self.dir)}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self, *names: str) -> None:
        for name in names or (tinyasr.LIBRARY, tinyasr.VAD, *tinyasr.PACKS.values()):
            (self.dir / name).touch()

    def test_the_languages_are_those_installed(self):
        self.assertEqual(tinyasr.languages(), [])
        self.install(tinyasr.LIBRARY, tinyasr.PACKS["hr"])
        self.assertEqual(tinyasr.languages(), [])                      # no speech detector yet
        self.install(tinyasr.VAD)
        self.assertEqual(tinyasr.languages(), ["hr"])
        self.install()
        self.assertEqual(get_stt_status()["tinyasr"], ["en", "hr", "de"])
        self.install(tinyasr.DETECTOR)
        self.assertEqual(get_stt_status()["tinyasr"], ["en", "hr", "de", "auto"])
        with mock.patch.dict(os.environ, {"STRATA_STT_ENGINE": "whisper"}):
            self.assertEqual(tinyasr.languages(), [])

    def route(self, language, tiny=None) -> tuple[str, list]:
        """(the text, what TinyASR was asked); Whisper's answer is "whisper"."""
        self.install()
        done = subprocess.CompletedProcess([], 0, "whisper", b"")
        with mock.patch.object(tinyasr, "transcribe", side_effect=tiny or (lambda *a: "tiny")) as asked, \
                mock.patch.object(transcribe.shutil, "which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(transcribe, "get_default_model_path", return_value="/m/ggml-base.bin"), \
                mock.patch.object(transcribe.subprocess, "run", return_value=done):
            return transcribe_audio(b"x", language=language), [c.args[1:3] for c in asked.call_args_list]

    def test_english_and_croatian_go_to_tinyasr(self):
        for lang in ("en-US", "en", None):
            self.assertEqual(self.route(lang), ("tiny", [("en", tinyasr.NAMES)]), lang)
        with mock.patch.dict(os.environ, {"STRATA_STT_HINT": "Bosch, Knipex."}):
            self.assertEqual(self.route("en"), ("tiny", [("en", "Bosch Knipex")]))
        self.assertEqual(self.route("hr-HR"), ("tiny", [("hr", "")]))   # no names: they replace Croatian words

    def test_other_languages_stay_on_whisper(self):
        for lang in ("fr-FR", "sr-RS", "ja"):
            self.assertEqual(self.route(lang), ("whisper", []), lang)

    def test_automatic_needs_the_detector(self):
        self.assertEqual(self.route("auto")[1], [("en", tinyasr.NAMES)])        # as before it: English
        self.install(tinyasr.DETECTOR)
        self.assertEqual(self.route("auto")[1], [("auto", tinyasr.NAMES)])
        self.assertEqual(self.route("de-DE")[1], [("de", "")])

    def test_silence_is_an_answer_and_a_failure_is_not(self):
        self.assertEqual(self.route("hr", tiny=lambda *a: "")[0], "")
        with mock.patch("builtins.print") as said:
            self.assertEqual(self.route("hr", tiny=tinyasr.TinyAsrError("no"))[0], "whisper")
        self.assertIn("TinyASR failed", said.call_args.args[0])

    def test_a_process_that_dies_is_an_error_and_never_sees_the_key(self):
        with mock.patch.dict(os.environ, {"STRATA_API_KEY": "k"}), \
                mock.patch.object(tinyasr.subprocess, "run", return_value=subprocess.CompletedProcess([], -6, b"", b"")) as run:
            with self.assertRaises(tinyasr.TinyAsrError):
                tinyasr.transcribe("a.wav", "en")
        self.assertNotIn("STRATA_API_KEY", run.call_args.kwargs["env"])

    def test_a_broken_install_is_an_error(self):
        self.install()                                                 # empty files, a real process
        wav = self.dir / "a.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(bytes(3200))
        with self.assertRaises(tinyasr.TinyAsrError):
            tinyasr.transcribe(str(wav), "en")

    def test_one_thread_per_real_core(self):
        for n in range(8):                                             # 4 cores of 2 threads: 0 and 4 share one
            d = self.dir / f"cpu{n}/topology"
            d.mkdir(parents=True)
            (d / "thread_siblings_list").write_text(f"{n % 4},{n % 4 + 4}\n")
        self.assertEqual(tinyasr.real_cores(set(range(8)), self.dir), {0, 1, 2, 3})
        self.assertEqual(tinyasr.real_cores({1, 5, 6}, self.dir), {1, 6})        # only CPUs it may use
        self.assertEqual(tinyasr.real_cores({1, 2}, self.dir / "none"), {1, 2})


# TinyASR's part of the live protocol: it "hears" the number of samples, and dies on a piece of 3
FAKE_LIVE = """
import json, sys
n, size = 0, -1
while size:
    print(json.dumps(["hr", f"{n} heard", ""]), flush=True)
    size = int.from_bytes(sys.stdin.buffer.read(4), "little")
    n += len(sys.stdin.buffer.read(size)) // 2
    if size == 6: sys.exit(1)
print(json.dumps(["hr", f"{n} in all", ""]), flush=True)
"""


class LiveText(unittest.TestCase):

    def setUp(self):
        self.asked = []
        def command(lang, wav_path, hint, names=""):
            self.asked.append((lang, wav_path, hint))
            self.names = names
            return [sys.executable, "-c", FAKE_LIVE]
        for patch in (mock.patch.object(tinyasr, "command", command),
                      mock.patch.object(tinyasr, "languages", return_value=["en", "hr"])):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: [s.close() for s in list(stt_live.SESSIONS.values())])

    def send(self, id_, samples, **more):
        return stt_live.handle({"id": id_, "audio": base64.b64encode(bytes(samples * 2)).decode(), **more})["text"]

    def refused(self, request) -> int:
        with self.assertRaises(stt_live.LiveError) as e:
            stt_live.handle(request)
        return e.exception.status

    def test_a_session_from_start_to_end(self):
        s = stt_live.handle({"language": "hr-HR"})
        self.assertEqual((s["text"], s["language"], self.asked), ("0 heard", "hr", [("hr", "--live", "")]))
        self.assertEqual(self.send(s["id"], 10), "10 heard")
        self.assertEqual(self.send(s["id"], 5), "15 heard")
        process = stt_live.SESSIONS[s["id"]].process
        self.assertEqual(self.send(s["id"], 5, end=True), "20 in all")
        self.assertEqual(stt_live.SESSIONS, {})
        self.assertIsNotNone(process.returncode)
        self.assertEqual(self.refused({"id": s["id"]}), 404)

    def test_english_gets_the_names(self):
        stt_live.handle({"language": "en-US"})
        self.assertEqual(self.asked, [("en", "--live", tinyasr.NAMES)])

    def test_the_conversation_s_words_go_with_english_only(self):
        words = "Tuchlauben, Graz2 abc " + "x" * 30
        stt_live.handle({"language": "en-US", "names": words})
        self.assertTrue(self.names.startswith("Tuchlauben"))
        stt_live.handle({"language": "hr-HR", "names": words})
        self.assertEqual(self.names, "")
        stt_live.handle({"language": "en", "names": ["not", "text"]})
        self.assertEqual(self.names, "")

    def test_what_is_refused(self):
        self.assertEqual(self.refused({"language": "de-DE"}), 409)
        for audio in ("%%", 5, base64.b64encode(b"abc").decode()):
            self.assertEqual(self.refused({"audio": audio}), 400, audio)
        self.assertEqual(self.asked, [])

    def test_a_process_that_dies_is_an_error_and_its_session_goes(self):
        s = stt_live.handle({"language": "en"})
        self.assertEqual(self.refused({"id": s["id"], "audio": base64.b64encode(bytes(6)).decode()}), 500)
        self.assertEqual(stt_live.SESSIONS, {})

    def test_forgotten_sessions_end(self):
        ids = [stt_live.handle({"language": "en"})["id"] for _ in range(3)]
        self.assertEqual(list(stt_live.SESSIONS), ids[1:])
        with mock.patch.object(stt_live, "SILENT_S", 0.1):
            self.send(ids[2], 1)
            stt_live.SESSIONS[ids[2]].timer.join(5)
        self.assertEqual(list(stt_live.SESSIONS), [ids[1]])

    def live(self, lang: str, pieces: list[int], hears=None, partial=("Upali",), words=None, quiet=0) -> list:
        """The lines live() writes for pieces of so many samples; hears: what the detector says of all the sound;
        words: what the check of the words makes of it; quiet: nobody speaks in so many pieces at the start."""
        lib = mock.Mock()
        lib.tinyasr_session_push.side_effect = lambda job, at, n: json.dumps(
            [{"type": "partial", "open": [{"text": w} for w in partial], "tail": [{"text": f"{job}:{n}"}] * bool(partial)}])
        lib.tinyasr_session_finish.return_value = json.dumps([{"type": "commit", "words": [{"text": "Hvala."}]}])
        models = mock.Mock(lib=lib, sounds_like="hr 0.40")
        models.job.side_effect = lambda new, context, lang, *rest: lang
        models.spoken.side_effect = lambda sound, now: (hears or {}).get(len(sound), now)
        self.checked = []                              # the lengths, now: the same array goes on growing
        models.best.side_effect = lambda sound, now, hint: self.checked.append(len(sound)) or (words or {}).get(len(sound), now)
        models.text.side_effect = lambda sound, lang, hint: f"all in {lang}"
        models.speech.side_effect = lambda sound: models.speech.call_count > quiet
        sound = b"".join((2 * n).to_bytes(4, "little") + bytes(2 * n) for n in [*pieces, 0])
        with mock.patch.object(tinyasr, "Models", return_value=models), mock.patch("builtins.print") as out, \
                mock.patch.object(tinyasr, "_installed", return_value=["en", "hr"]), \
                mock.patch.object(tinyasr.sys, "stdin", mock.Mock(buffer=io.BytesIO(sound))):
            tinyasr.live(Path("."), lang, "")
        self.detected = models.spoken.call_count
        self.pushed = [(c.args[0], c.args[2]) for c in lib.tinyasr_session_push.call_args_list]
        return [json.loads(c.args[0])[:2] for c in out.call_args_list]

    def test_the_end_adds_nothing_when_no_word_is_in_progress(self):
        self.assertEqual(self.live("hr", [2], partial=())[-1], ["hr", ""])
        self.assertEqual(self.live("hr", [2])[-1], ["hr", "Hvala."])

    def test_automatic_changes_language_and_hears_the_start_again(self):
        second = 16000
        lines = self.live("auto", [second] * 4, hears={2 * second: "hr", 3 * second: "hr"})
        self.assertEqual(lines[:4], [["en", ""], ["en", "Upali en:16000"], ["hr", "Upali hr:32000"], ["hr", "Upali hr:16000"]])
        self.assertEqual(lines[-1][0], "hr")

    def test_automatic_stops_listening_for_the_language(self):
        self.live("auto", [16000] * 30)
        self.assertEqual(self.detected, 5)                             # after 2 s, then with the words: 3, 6, 10, 15 s

    def test_waiting_before_the_first_word_does_not_count(self):
        """20 s of quiet used up every check, and what came then was heard as English: German gave no text at all."""
        block, quiet = tinyasr.BLOCK, 63
        lines = self.live("auto", [block] * (quiet + 9), hears={5 * block: "hr"}, partial=(), quiet=quiet)
        self.assertEqual([lines[quiet][0], lines[quiet + 1][0], lines[-1][0]], ["en", "hr", "hr"])
        self.assertIn(("hr", 5 * block), self.pushed)                  # the first word, and a good second before it
        self.assertEqual(self.checked[0], 10 * block)                  # 3 s after that the words are checked

    def test_a_noise_is_not_a_word(self):
        """A cough is speech for the detector, but has no text in any language: the checks start over after it."""
        block = tinyasr.BLOCK
        self.live("auto", [block] * 60, partial=(), words={10 * block: None})
        self.assertEqual(set(self.checked[:-1]), {10 * block})         # never a later one, in 19 s
        # words in the box say that somebody has spoken: nothing of that sound may be lost
        self.live("auto", [block] * 30, words={10 * block: None})
        self.assertEqual(self.checked[:2], [10 * block, 19 * block])

    def test_the_words_overrule_the_detector_and_that_stays_until_the_next_check(self):
        second = 16000
        lines = self.live("auto", [second] * 7, hears={n * second: "hr" for n in range(2, 8)},
                          words={3 * second: "de", 6 * second: "de", 7 * second: "de"})
        self.assertEqual([lang for lang, _ in lines], ["en", "en", "hr", "de", "de", "de", "de", "de", "de"])

    def test_best_language_by_real_words(self):
        """German with a Croatian accent: the detector says Croatian, whose text is no words."""
        models = tinyasr.Models.__new__(tinyasr.Models)
        def best(heard: str, **texts) -> str:
            models.d, models.sounds_like = Path("."), "x 0.50"
            models.text = lambda sound, lang, hint: texts.get(lang, "")
            models.words = mock.Mock(lists={"en": 1, "hr": 1, "de": 1})
            def share(text: str, lang: str, hint: str) -> float | None:
                real = [w.islower() for w in text.split() if not w.isdigit()]
                return sum(real) / len(real) if real else None
            models.words.share = share
            with mock.patch.object(tinyasr, "_installed", return_value=["en", "hr", "de"]):
                return models.best([], heard, "")
        self.assertEqual(best("hr", hr="KANCEDUBITE donijeli", de="kannst du bitte deutsch", en="CAN DO"), "de")
        self.assertEqual(models.sounds_like, "x 0.50; words hr 0.50, en 0.00, de 1.00")
        self.assertEqual(best("hr", hr="kako je vrijeme", de="wie ist es"), "hr")             # real words: no other is asked
        self.assertEqual(best("en", en="okay RAY", de="okay ray"), "en")                       # two words can be anything
        self.assertEqual(best("en", en="ONE two three", de="ONE zwei drei"), "en")             # no clear winner
        self.assertEqual(best("en", en="7 8 9 10", hr="sedam osam devet deset"), "en")          # numbers fit every language
        self.assertEqual(best("en", de="guten morgen zusammen"), "de")                         # no English text at all
        self.assertIsNone(best("hr"))                                                          # nobody spoke

    def test_the_word_lists(self):
        words = tinyasr.Words(tinyasr.folder())
        if set(words.lists) != {"en", "hr", "de"}:
            self.skipTest("the word lists are not installed")
        self.assertGreater(words.share("Kannst du bitte Deutsch mit mir sprechen?", "de"), 0.9)
        self.assertGreater(words.share("Možeš li napraviti vremensku prognozu za sutra?", "hr"), 0.9)
        self.assertLess(words.share("Can stubitet Deutschmit minch prehem.", "hr"), 0.3)
        self.assertEqual(words.share("Qwen let Zagreb Zolans", "en"), words.share("let Zolans", "en"))
        self.assertIsNone(words.share("7, 8, 9, 10. Ray, rocm!", "en"))
        self.assertIsNone(words.share("Jellyfin.", "en", "Jellyfin"))
        # only words that no list knows: not English, German or Croatian ones, whatever their capitals
        self.assertEqual(words.rare("Jellyfin Kitchen Wetter Kakvo Jellyfin Mikrotik"), ["Jellyfin", "Mikrotik"])
        self.assertEqual(tinyasr.Words(Path("/nonexistent")).lists, {})

    def test_automatic_decides_a_short_command_at_its_end(self):
        self.assertEqual(self.live("auto", [16000], hears={16000: "hr"})[-1], ["hr", "all in hr"])

    def test_how_sure_the_detector_must_be(self):
        models = tinyasr.Models.__new__(tinyasr.Models)
        models.d, models.detector, models.sounds_like, models.lib = Path("."), 1, "", mock.Mock()
        def hears(sure: float, seconds: float, found: int = 1) -> str:
            def detect(model, at, n, languages, lang, size, p):
                lang.value, p._obj.value = b"hr", sure
                return found
            models.lib.tinylid_detect.side_effect = detect
            return models.spoken(tinyasr._floats([0] * int(seconds * 16000)), "en")
        self.assertEqual([hears(0.4, 2), hears(0.1, 2), hears(0.1, 6), hears(0.0, 6, found=0)], ["hr", "en", "hr", "en"])
        self.assertEqual(models.sounds_like, "hr 0.10")

    def test_whether_somebody_speaks(self):
        models = tinyasr.Models.__new__(tinyasr.Models)
        models.detector, models.lib = 1, mock.Mock()
        def hears(speech_samples: int) -> bool:
            models.lib.tinylid_speech.return_value = speech_samples
            return models.speech(tinyasr._floats([0] * 100))
        self.assertEqual([hears(0), hears(60), hears(-1)], [False, True, True])   # -1: it cannot tell, so we listen
        self.assertFalse(models.speech(tinyasr._floats([])))

    def test_a_chosen_language_is_never_changed(self):
        self.assertEqual(self.live("en", [16000] * 3, hears={32000: "hr"})[-1][0], "en")
        self.assertEqual(self.detected, 0)

    def test_words_are_corrected_until_they_are_final(self):
        w = lambda *t: [{"text": x} for x in t]
        done, open_ = tinyasr.heard([], [], [{"type": "partial", "open": w("Check"), "tail": w("rocket.")}])
        self.assertEqual((done, open_), ([], ["Check", "rocket."]))
        self.assertEqual(tinyasr.heard(done, open_, [{"type": "eou"}]), (done, open_))
        done, open_ = tinyasr.heard(done, open_, [{"type": "commit", "words": w("Check", "ROCm.")},
                                                  {"type": "partial", "open": [], "tail": w("Then")}, {"type": "eou"}])
        self.assertEqual((done, open_), (["Check", "ROCm."], ["Then"]))


if __name__ == "__main__":
    unittest.main()
