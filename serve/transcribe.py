"""serve/transcribe.py - local speech-to-text audio transcription: TinyASR for English and Croatian (serve/tinyasr.py),
whisper.cpp / whisper for every other language and when TinyASR is missing or fails.

Provides OpenAI-compatible audio transcription (POST /v1/audio/transcriptions)
running 100% locally on the user's PC with zero cloud connections.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from serve import tinyasr


# Names the speech models do not know (Whisper base wrote "rock conversion" for "ROCm version"), given as a hint.
# STRATA_STT_HINT replaces the list; set to nothing, it turns the hint off.
NAMES_HINT = "Ray, Strata, SolidCraft, ROCm, Zagreb, Home Assistant, Qwen, Piper, Claude, Antigravity."


class TranscriptionError(Exception):
    """Raised when audio transcription fails."""
    pass


def get_default_model_path() -> str | None:
    """Finds the best available local whisper model."""
    candidates = [
        os.path.expanduser("~/.local/share/whisper/models/ggml-base.bin"),
        os.path.expanduser("~/.local/share/whisper/models/ggml-tiny.bin"),
        os.path.expanduser("~/.local/share/whisper/models/ggml-small.bin"),
        os.path.expanduser("~/.cache/whisper/ggml-base.bin"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def get_stt_status() -> dict:
    """Returns the local STT capability status."""
    whisper_cli = shutil.which("whisper-cli")
    ffmpeg = shutil.which("ffmpeg")
    model_path = get_default_model_path()
    has_python_whisper = bool(shutil.which("whisper"))

    tiny = tinyasr.languages()

    available = bool(ffmpeg and (whisper_cli and model_path or has_python_whisper or tiny))
    return {
        "available": available,
        "engine": "whisper-cli" if (whisper_cli and model_path) else ("openai-whisper" if has_python_whisper else None),
        "tinyasr": tiny,                    # the languages TinyASR takes before Whisper is asked
        "model": os.path.basename(model_path) if model_path else None,
        "ffmpeg": bool(ffmpeg),
    }


def names_hint(lang_code: str | None, names: str = NAMES_HINT) -> str | None:
    """The names hint for a request without its own prompt.  English only (whisper-cli's default when no language is
    given): the hint is not tested with other languages."""
    if lang_code not in (None, "en"):
        return None
    return os.environ.get("STRATA_STT_HINT", names).strip() or None


def tiny_hint(lang_code: str | None) -> str:
    """TinyASR's names: a list of words it prefers, not a text to go on from (a request's own prompt is Whisper's)."""
    return re.sub(r"[,.;\s]+", " ", names_hint(None if lang_code == "auto" else lang_code, tinyasr.NAMES) or "").strip()


def spoken_names(names, hint: str) -> str:
    """The conversation's words that may be names (the web app sends them), for TinyASR; none when the hint is off."""
    return " ".join(re.findall(r"[^\W\d_]{4,24}", names)[-200:]) if hint and isinstance(names, str) else ""


def language_code(language: str | None) -> str | None:
    """"en-US" -> "en"; None when the request names no language; "auto" when TinyASR can detect it."""
    if (language or "").strip().lower() == "auto" and tinyasr.ready("auto"):
        return "auto"
    if language and language.strip() and language.strip().lower() != "auto":
        return language.strip().split("-")[0].split("_")[0].lower()
    return None


def clean_transcript(text: str) -> str:
    """Cleans whisper-cli standard output of runtime logs and timestamps."""
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Skip engine / miniaudio log lines
        if line.startswith("read_audio_data:") or line.startswith("load_backend:") or line.startswith("whisper_"):
            continue
        # Strip timestamps in brackets if present e.g. [00:00:00.000 --> 00:00:02.000]
        line = re.sub(r"\[\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}\]", "", line).strip()
        if line:
            lines.append(line)
    return " ".join(lines).strip()


def transcribe_audio(
    audio_bytes: bytes,
    language: str | None = None,
    prompt: str | None = None,
    timeout_s: float = 30.0,
    names: str = "",
) -> str:
    """Transcribes raw audio bytes (WebM, OGG, WAV, MP3, etc.) using local TinyASR or Whisper.

    Args:
        audio_bytes: Binary audio payload.
        language: Language code (e.g. 'en', 'en-US', 'de', 'hr') or None/'auto'.
        prompt: Optional initial prompt for Whisper (default: names_hint); TinyASR gets names_hint only.
        names: Words of the open conversation that may be names (spoken_names), for TinyASR.
        timeout_s: Maximum execution duration in seconds.

    Returns:
        Transcribed plain text string.
    """
    if not audio_bytes:
        return ""

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise TranscriptionError("ffmpeg is not installed on the system; required for audio transcoding")

    whisper_cli = shutil.which("whisper-cli")
    model_path = get_default_model_path()

    with tempfile.TemporaryDirectory(prefix="strata_stt_") as tmpdir:
        raw_path = os.path.join(tmpdir, "input.raw")
        wav_path = os.path.join(tmpdir, "converted.wav")

        with open(raw_path, "wb") as f:
            f.write(audio_bytes)

        # 1. Transcode input audio to standard 16kHz mono 16-bit PCM WAV via ffmpeg
        ff_cmd = [
            ffmpeg, "-y", "-i", raw_path,
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
            wav_path,
        ]
        try:
            ff_proc = subprocess.run(ff_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10.0)
            if ff_proc.returncode != 0:
                err_msg = ff_proc.stderr.decode("utf-8", errors="ignore").strip()
                raise TranscriptionError(f"ffmpeg conversion failed: {err_msg[:200]}")
        except subprocess.TimeoutExpired:
            raise TranscriptionError("ffmpeg audio transcoding timed out")

        lang_code = language_code(language)

        # 2. TinyASR for its languages; no language is English, as in whisper-cli
        if tinyasr.ready(lang_code or "en"):
            try:
                hint = tiny_hint(lang_code)
                return tinyasr.transcribe(wav_path, lang_code or "en", hint, timeout_s, spoken_names(names, hint))
            except tinyasr.TinyAsrError as e:
                print(f"[strata] stt: TinyASR failed ({e}); using Whisper", flush=True)

        # 3. Transcribe via whisper-cli (C++ engine) if model exists
        if whisper_cli and model_path:
            cmd = [whisper_cli, "-m", model_path, "-f", wav_path, "-nt", "-np"]
            if lang_code:
                cmd.extend(["-l", lang_code])
            prompt = prompt or names_hint(lang_code)
            if prompt:
                cmd.extend(["--prompt", prompt])

            try:
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s, text=True)
                if proc.returncode != 0:
                    err_msg = proc.stderr.strip()
                    raise TranscriptionError(f"whisper-cli error: {err_msg[:200]}")
                return clean_transcript(proc.stdout)
            except subprocess.TimeoutExpired:
                raise TranscriptionError("whisper-cli transcription timed out")

        # 4. Fallback to /usr/bin/whisper (Python CLI)
        py_whisper = shutil.which("whisper")
        if py_whisper:
            cmd = [py_whisper, wav_path, "--output_dir", tmpdir, "--output_format", "txt"]
            if lang_code and lang_code != "auto":
                cmd.extend(["--language", lang_code])
            try:
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s, text=True)
                txt_out = os.path.join(tmpdir, "converted.txt")
                if os.path.exists(txt_out):
                    with open(txt_out, "r", encoding="utf-8") as f:
                        return f.read().strip()
                return clean_transcript(proc.stdout)
            except subprocess.TimeoutExpired:
                raise TranscriptionError("whisper command timed out")

        raise TranscriptionError("No local speech engine or model found on the system")
