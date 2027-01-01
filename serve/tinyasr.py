"""serve/tinyasr.py - TinyASR (Telegram, Apache-2.0) for dictation in English, Croatian and German.

serve/transcribe.py asks ready() and calls transcribe(); any other language, a missing install or a failure goes to
Whisper.  tools/install_tinyasr.sh puts the library and the language packs in ~/.local/share/tinyasr.

Live text while the user speaks: serve/stt_live.py keeps this file running with --live (live() below).

Each transcription is one short process (this file run as a script), like whisper-cli and piper: the library ends its
process on an internal error (panic = abort), which must not be the server's.  Loading takes about 0.2 s.

It runs on the processor only, one thread per real core (the user's choice, 2026-12-30): real_cores().
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PACKS = {"en": "en-ru-uk.tzf", "hr": "bg-sr-hr-bs-sl-mk.tzf", "de": "fr-de.tzf"}       # one language per recognition
LIBRARY, VAD, DETECTOR = "libtinyasr.so", "silero_vad.onnx", "tinylid.bin"
# "auto": it starts in the first installed language and changes to the one the detector (tinylid) hears, from this many
# seconds of sound on.  At first it must be this sure: real clips of just "Okay, Ray" often sounded most like
# Croatian, at a low probability.  From SETTLED_S on the likeliest language is enough: sound from a room
# can leave every language under 0.1, and of 80 English commands none sounded most like another (2026-12-30).
LISTEN_FROM_S, SURE, SETTLED_S = 1.5, 0.3, 5.0
# The detector goes by the sound, so an accent misleads it: German spoken by a Croatian was heard as Croatian, up to
# 0.77.  After these seconds of sound and at the end the written words are checked too (Models.best()): a text of which
# less than REAL (by letters) is words of its language gives way to one in another language with more, by MARGIN.  In
# the right language 0.81 to 1 was real words, in the wrong one mostly 0 to 0.5 (2026-12-30).  The words alone cannot
# decide: the Croatian model writes some English sentences in good Croatian.
CHECK_WORDS_S, REAL, MARGIN = (3.0, 6.0, 10.0, 15.0), 0.7, 0.2
# These times count from when somebody begins to speak.  The time people take to think must not: with 15 s of quiet first
# every check was used up, and German after that gave no text at all (2027-01-01).  At least BEFORE_SPEECH samples (1 s)
# are kept from before, because the first word may begin in them.  The rest goes in whole BLOCKs, what the model takes at
# a time: then the text stays exactly the one of the uncut sound.
BEFORE_SPEECH, BLOCK = 16000, 5120
WORDS = {"en": "en_US", "hr": "hr_HR", "de": "de_DE"}      # Hunspell word lists in the folder's words/; none: no check
# The names given to its context biasing, English only.  Rare words only: with "Ray", "Claude", "Piper" and "Home
# Assistant" in the list it wrote them into 9 of 42 real clips where nobody said them; with these, into none.
NAMES = "Strata SolidCraft ROCm Zagreb Qwen"
# How strongly the hint's names are preferred (2026-12-30, 40 commands): at 3 "SolidCraft" and "ROCm" are still missed,
# at 5 names are written twice, at 8 the text is ruined.
HINT_STRENGTH = 4.0
# The web app sends the capitalised words of the open conversation too.  Of these, only the newest MOST_NAMES of 4 letters
# and more that are in none of the word lists join the hint (Words.rare): names that sound like everyday words get
# written where nobody said them.  Measured 2027-01-01 with 10 names in 40 sentences and 48 other clips: 13 of 40 names right
# without them; with them 34 at strength 4, with a wrong name in some clips; 36 at strength 3, and never a wrong one.
MOST_NAMES, NAMES_STRENGTH = 12, 3.0
CPUS = Path("/sys/devices/system/cpu")


class TinyAsrError(Exception):
    """TinyASR could not transcribe; the caller falls back to Whisper."""


def folder() -> Path:
    return Path(os.environ.get("STRATA_TINYASR_DIR") or os.path.expanduser("~/.local/share/tinyasr"))


def languages() -> list[str]:
    """The languages TinyASR takes now, "auto" with them when it can detect which.  STRATA_STT_ENGINE=whisper turns
    it off."""
    if os.environ.get("STRATA_STT_ENGINE", "").strip().lower() == "whisper":
        return []
    d = folder()
    if not ((d / LIBRARY).is_file() and (d / VAD).is_file()):
        return []
    found = _installed(d)
    return found + ["auto"] if len(found) > 1 and (d / DETECTOR).is_file() else found


def _installed(d: Path) -> list[str]:
    return [lang for lang, pack in PACKS.items() if (d / pack).is_file()]


def ready(lang: str) -> bool:
    return lang in languages()


ENV = {"LANG": "C.UTF-8"}                             # the process's own: the server's holds the API key


def command(lang: str, wav_path: str, hint: str | None, names: str = "") -> list[str]:
    """The process for one recognition; wav_path "--live" reads sound from its input instead (live()).  names: words of
    the conversation that may be names (Words.rare chooses)."""
    return [sys.executable, "-I", "-S", os.path.abspath(__file__), str(folder()), lang, wav_path, hint or "", names]


def transcribe(wav_path: str, lang: str, hint: str | None = None, timeout_s: float = 30.0, names: str = "") -> str:
    """The text of a 16 kHz mono 16-bit WAV; "" when nobody speaks in it."""
    try:
        r = subprocess.run(command(lang, wav_path, hint, names), capture_output=True, timeout=timeout_s, env=ENV)
    except subprocess.TimeoutExpired:
        raise TinyAsrError("timed out") from None
    except OSError as e:
        raise TinyAsrError(f"could not start: {e}") from None
    if r.returncode != 0:
        why = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise TinyAsrError((why[-1] if why else f"exit code {r.returncode}")[:200])
    return r.stdout.decode("utf-8", "replace").strip()


def real_cores(allowed: set[int], cpus: Path = CPUS) -> set[int]:
    """One CPU number per real core of those allowed: the lowest of each group of hardware threads."""
    cores = {}
    for n in sorted(allowed):
        try:
            group = (cpus / f"cpu{n}/topology/thread_siblings_list").read_text().strip()
        except OSError:
            group = str(n)                            # unknown: a core of its own
        cores.setdefault(group, n)
    return set(cores.values())


# --- the process --------------------------------------------------------------------------------------------------

def _library(path: Path):
    lib, ptr, text = ctypes.CDLL(str(path)), ctypes.c_void_p, ctypes.c_char_p
    for name, result, args in (
            ("tinyasr_load_file", ptr, [text, text, text, ctypes.c_size_t]),
            ("tinyasr_set_threads", None, [ptr, ctypes.c_uint32]),
            ("tinyasr_file_new", ptr, [ptr, text, ctypes.c_uint32, text, ctypes.c_size_t]),
            ("tinyasr_file_set_context", None, [ptr, text, text, text, ctypes.c_float]),
            ("tinyasr_file_push", None, [ptr, ptr, ctypes.c_size_t]),
            ("tinyasr_file_finish", None, [ptr]),
            ("tinyasr_file_next", text, [ptr]),
            ("tinyasr_file_free", None, [ptr]),
            ("tinyasr_session_new", ptr, [ptr, text, ptr, ctypes.c_uint32, ctypes.c_int, text, ctypes.c_size_t]),
            ("tinyasr_session_set_context", None, [ptr, text, text, text, ctypes.c_float]),
            ("tinyasr_session_push", text, [ptr, ptr, ctypes.c_size_t]),
            ("tinyasr_session_finish", text, [ptr]),
            ("tinyasr_session_free", None, [ptr]),
            ("tinylid_load", ptr, [text, ctypes.c_size_t]),
            ("tinylid_set_vad", ctypes.c_int32, [ptr, text, ctypes.c_size_t]),
            ("tinylid_set_threads", None, [ptr, ctypes.c_uint32]),
            ("tinylid_speech", ctypes.c_int64, [ptr, ptr, ctypes.c_size_t, ptr]),
            ("tinylid_detect", ctypes.c_int32, [ptr, ptr, ctypes.c_size_t, text, text, ctypes.c_size_t, ptr])):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, args
    return lib


def _samples(wav_path: str):
    import array
    import wave
    with wave.open(wav_path, "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise SystemExit("not a 16 kHz mono 16-bit WAV")
        pcm = array.array("h", w.readframes(w.getnframes()))
    return _floats(pcm)


def _floats(pcm):
    import array
    return array.array("f", (s / 32768.0 for s in pcm))


class Words:
    """The word lists: how much of a text is words of its language."""

    def __init__(self, d: Path):
        self.lists = {}
        try:
            self.lib = ctypes.CDLL("libhunspell-1.7.so.0")
        except OSError:
            return
        ptr, text = ctypes.c_void_p, ctypes.c_char_p
        self.lib.Hunspell_create.restype, self.lib.Hunspell_create.argtypes = ptr, [text, text]
        self.lib.Hunspell_spell.argtypes = [ptr, text]
        self.lib.Hunspell_get_dic_encoding.restype, self.lib.Hunspell_get_dic_encoding.argtypes = text, [ptr]
        for lang, name in WORDS.items():
            rules, words = d / "words" / f"{name}.aff", d / "words" / f"{name}.dic"
            if rules.is_file() and words.is_file():
                made = self.lib.Hunspell_create(os.fsencode(rules), os.fsencode(words))
                self.lists[lang] = made, self.lib.Hunspell_get_dic_encoding(made).decode()

    def _real(self, word: str, lang: str) -> bool:
        made, encoding = self.lists[lang]
        try:
            return any(self.lib.Hunspell_spell(made, w.encode(encoding)) for w in (word, word.lower(), word.capitalize()))
        except UnicodeEncodeError:
            return False

    def rare(self, names: str) -> list[str]:
        """Those of the words that no list knows, the newest MOST_NAMES (they come oldest first)."""
        found = [w for w in dict.fromkeys(names.split()) if len(w) >= 4 and w.isalpha()
                 and not any(self._real(w, lang) for lang in self.lists)]
        return found[-MOST_NAMES:] if self.lists else []

    def share(self, text: str, lang: str, hint: str = "") -> float | None:
        """0 (no real words) to 1, by letters.  The hint's names count for nothing: they get into misheard text too.
        None when no word is left to judge.  Numbers are written as digits, and "7, 8, 9, 10." fits every language: as
        0 it lost to the Croatian text of the same sound, "Sedam, osam, devet, deset." (2027-01-01)."""
        names = {"ray", *NAMES.lower().split(), *hint.lower().split()}
        words = [w for w in re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", text) if w.lower() not in names]
        return sum(len(w) for w in words if self._real(w, lang)) / sum(map(len, words)) if words else None


class Models:
    """The library with the models it has loaded, on one thread per real core."""

    def __init__(self, d: Path):
        self.d, self.threads, self.loaded, self.detector, self.sounds_like, self.words = d, 1, {}, None, "", None
        self.strength = HINT_STRENGTH
        if hasattr(os, "sched_setaffinity"):          # before the library starts its threads: they inherit it
            cores = real_cores(os.sched_getaffinity(0))
            os.sched_setaffinity(0, cores)
            self.threads = len(cores)
        self.lib, self.err = _library(d / LIBRARY), ctypes.create_string_buffer(512)

    def _or_exit(self, made):
        if not made:
            raise SystemExit(self.err.value.decode("utf-8", "replace") or "TinyASR refused a model")
        return made

    def job(self, new, set_context, lang: str, hint: str, *options):
        """A recognition in lang; the hint's names are English."""
        if lang not in self.loaded:
            self.loaded[lang] = self._or_exit(self.lib.tinyasr_load_file(
                os.fsencode(self.d / PACKS[lang]), os.fsencode(self.d / VAD), self.err, 512))
            self.lib.tinyasr_set_threads(self.loaded[lang], self.threads)
        job = self._or_exit(new(self.loaded[lang], lang.encode(), *options, self.err, 512))
        if hint and lang == "en":
            set_context(job, hint.encode(), None, None, self.strength)
        return job

    def _detector(self):
        if self.detector is None:
            model, vad = (self.d / DETECTOR).read_bytes(), (self.d / VAD).read_bytes()
            self.detector = self._or_exit(self.lib.tinylid_load(model, len(model)))
            self.lib.tinylid_set_vad(self.detector, vad, len(vad))
            self.lib.tinylid_set_threads(self.detector, self.threads)
        return self.detector

    def speech(self, sound) -> bool:
        """Whether somebody speaks in the sound."""
        only_speech = (ctypes.c_float * len(sound))()
        return bool(sound) and self.lib.tinylid_speech(self._detector(), sound.buffer_info()[0], len(sound), only_speech) != 0

    def spoken(self, sound, otherwise: str) -> str:
        """The installed language spoken in the sound; otherwise when nobody speaks or it is not sure."""
        lang, sure = ctypes.create_string_buffer(32), ctypes.c_float()
        found = self.lib.tinylid_detect(self._detector(), sound.buffer_info()[0], len(sound),
                                        ",".join(_installed(self.d)).encode(), lang, 32, ctypes.byref(sure))
        if found != 1:
            return otherwise
        self.sounds_like = f"{lang.value.decode()} {sure.value:.2f}"          # for the server's log
        return lang.value.decode() if sure.value >= SURE or len(sound) >= SETTLED_S * 16000 else otherwise

    def text(self, sound, lang: str, hint: str) -> str:
        """All of the sound as text, in one go."""
        lib, words = self.lib, []
        sound = sound + _floats([0] * 8000)           # half a second of silence, so the last word is not cut
        job = self.job(lib.tinyasr_file_new, lib.tinyasr_file_set_context, lang, hint, 0)
        lib.tinyasr_file_push(job, sound.buffer_info()[0], len(sound))
        lib.tinyasr_file_finish(job)
        while (piece := lib.tinyasr_file_next(job)) is not None:
            words += [w["text"] for w in json.loads(piece)]
        lib.tinyasr_file_free(job)
        return " ".join(words)

    def _words(self) -> Words:
        if self.words is None:
            self.words = Words(self.d)
        return self.words

    def with_names(self, hint: str, names: str) -> str:
        """The hint with the conversation's rare names."""
        have = {w.lower() for w in hint.split()}
        more = [w for w in self._words().rare(names) if w.lower() not in have] if names else []
        if more:
            self.strength = NAMES_STRENGTH
        return " ".join([*hint.split(), *more])

    def best(self, sound, lang: str, hint: str) -> str | None:
        """lang, which the detector heard, or the language whose text of the sound has clearly more real words.  None
        when there is no text in any of them: then nobody has said a word."""
        lists = self._words().lists
        if lang not in lists:
            return lang
        text = self.text(sound, lang, hint)
        share = self.words.share(text, lang, hint)
        if text and share is None:                    # only numbers or names: nothing but the sound to go by
            return lang
        # no text is 0: the English model, for example, can miss a whole German sentence
        real, said = {lang: share or 0.0}, bool(text)
        if real[lang] < REAL:
            for other in _installed(self.d):
                if other != lang and other in lists:
                    text = self.text(sound, other, hint)
                    said = said or bool(text)
                    # a word or two can be anything
                    real[other] = self.words.share(text, other, hint) or 0.0 if len(text.split()) > 2 else 0.0
        if not said:
            return None
        self.sounds_like += "; words " + ", ".join(f"{k} {v:.2f}" for k, v in real.items())
        most = max(real, key=real.get)
        return most if real[most] >= max(REAL, real[lang] + MARGIN) else lang


def recording(d: Path, lang: str, wav_path: str, hint: str, names: str = "") -> None:
    """Writes the text of a WAV file."""
    pcm, models = _samples(wav_path), Models(d)
    hint = models.with_names(hint, names)
    if lang == "auto":
        spoken = models.spoken(pcm, _installed(d)[0])
        lang = models.best(pcm, spoken, hint) or spoken
    sys.stdout.buffer.write(models.text(pcm, lang, hint).encode("utf-8"))


def heard(done: list[str], may_change: list[str], events: list[dict]) -> tuple[list[str], list[str]]:
    """(the words that stay, the words that may still change) after a session's events; none: as they were."""
    for e in events:
        if e["type"] == "commit":
            done, may_change = done + [w["text"] for w in e["words"]], []
        elif e["type"] == "partial":
            may_change = [w["text"] for w in e["open"] + e["tail"]]
    return done, may_change


class Session:
    """One live recognition: what was said so far, in one language."""

    def __init__(self, models: Models, lang: str, hint: str):
        self.lib, self.lang, self.done, self.may_change = models.lib, lang, [], []
        self.job = models.job(self.lib.tinyasr_session_new, self.lib.tinyasr_session_set_context, lang, hint, None, 0, 0)

    def push(self, sound) -> None:
        self._heard(self.lib.tinyasr_session_push(self.job, sound.buffer_info()[0], len(sound)))

    def finish(self) -> None:
        """Half a second of silence first, so that a last word shows before the end.  With none in progress the end
        adds nothing: in Croatian it makes up "Hvala." after silence, every time (2026-12-30)."""
        self.push(_floats([0] * 8000))
        if self.may_change:
            self._heard(self.lib.tinyasr_session_finish(self.job))

    def _heard(self, events: bytes) -> None:
        self.done, self.may_change = heard(self.done, self.may_change, json.loads(events))


def live(d: Path, lang: str, hint: str, names: str = "") -> None:
    """Live text.  Input: 4 bytes of length (little endian), then that much 16 kHz mono 16-bit sound, again and again;
    length 0 is the end.  Output when loaded and after each piece: one JSON line [language, everything said so far, what
    the detector last heard].

    "auto": when the detector hears another language than the one it writes in, or the words show one, a new session
    takes all the sound since somebody began to speak.  From the first check of the words on, the language changes only
    at a check."""
    import array
    models, detect = Models(d), lang == "auto"
    hint = models.with_names(hint, names) if names else hint
    session = Session(models, _installed(d)[0] if detect else lang, hint)
    everything, size, checks, began = array.array("f"), -1, list(CHECK_WORDS_S), False
    while size:
        print(json.dumps([session.lang, " ".join(session.done + session.may_change), models.sounds_like]), flush=True)
        head = sys.stdin.buffer.read(4)
        if len(head) < 4:                             # the server is gone
            return
        size = int.from_bytes(head, "little")
        sound = _floats(array.array("h", sys.stdin.buffer.read(size)))
        if detect:
            everything.extend(sound)
            written = bool(session.done or session.may_change)
            began = began or written or models.speech(everything)
            # the end is the last chance for a command shorter than LISTEN_FROM_S
            check = not size or len(everything) >= checks[0] * 16000
            if began and (check or len(checks) == len(CHECK_WORDS_S) and len(everything) >= LISTEN_FROM_S * 16000):
                spoken = models.spoken(everything, session.lang)
                if check:
                    best = models.best(everything, spoken, hint)
                    began = bool(best or written)     # else it was only a cough, or some other noise
                    spoken = best or session.lang
                if check and began:
                    checks = [s for s in checks if s * 16000 > len(everything)]
                if spoken != session.lang and not size:
                    print(json.dumps([spoken, models.text(everything, spoken, hint), models.sounds_like]), flush=True)
                    return
                if spoken != session.lang:
                    models.lib.tinyasr_session_free(session.job)
                    session, sound = Session(models, spoken, hint), everything
                detect = bool(checks)
            if not began:
                del everything[:max(0, len(everything) - BEFORE_SPEECH) // BLOCK * BLOCK]
        if len(sound):
            session.push(sound)
    session.finish()
    print(json.dumps([session.lang, " ".join(session.done + session.may_change), models.sounds_like]), flush=True)


def main(argv: list[str]) -> None:
    d, lang, wav_path, hint, names = Path(argv[0]), argv[1], argv[2], argv[3], argv[4] if len(argv) > 4 else ""
    if wav_path == "--live":
        live(d, lang, hint, names)
    else:
        recording(d, lang, wav_path, hint, names)


if __name__ == "__main__":
    main(sys.argv[1:])
