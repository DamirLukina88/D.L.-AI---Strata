"""serve/stt_live.py - live dictation text: words appear while the user speaks and are corrected as more is heard.

POST /v1/audio/live, JSON, sent by serve/web/app-03-stt.js one request at a time:
  {"language": "hr-HR"} or "auto"            starts a session  -> {"id": ..., "text": "", "language": "hr"}
   and "names": "Tuchlauben ..."             words of the conversation that may be names (transcribe.spoken_names)
  {"id": ..., "audio": <base64 sound>}       the next piece    -> {"id": ..., "text": everything said so far}
  {"id": ..., "audio": ..., "end": true}     the last piece    -> the final text; the session is gone
Sound: 16 kHz mono 16-bit little endian.  TinyASR's languages only (serve/tinyasr.py); without this the web app sends
the whole recording to /v1/audio/transcriptions, as it does when anything here fails.
"""
from __future__ import annotations

import base64
import binascii
import json
import secrets
import subprocess
import threading

from serve import tinyasr, transcribe

MAX_SESSIONS = 2                                      # a new one ends the oldest (a closed tab never says goodbye)
SILENT_S = 20.0                                       # a piece comes every 0.3 s; also the limit for one answer
MAX_PIECE = 16000 * 2 * 60                            # one minute, the longest the web app records


class LiveError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Session:
    def __init__(self, lang: str, hint: str, names: str = ""):
        self.id = secrets.token_urlsafe(16)
        self.lock = threading.Lock()
        self.asked, self.language, self.text, self.sounds_like, self.samples = lang, lang, "", "", 0
        self.timer: threading.Timer | None = None
        self.process = subprocess.Popen(tinyasr.command(lang, "--live", hint, names), env=tinyasr.ENV, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._wait_again()
        self._answer()                                # loaded

    def _wait_again(self) -> None:
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(SILENT_S, self.close)
        self.timer.daemon = True
        self.timer.start()

    def _answer(self) -> None:
        try:
            self.language, self.text, self.sounds_like = json.loads(self.process.stdout.readline())
        except ValueError:                            # it died, or close() ended it
            self.close()
            raise LiveError(500, "TinyASR stopped") from None

    def push(self, pcm: bytes, end: bool) -> str:
        with self.lock:
            self._wait_again()
            try:
                for piece in ([pcm] if pcm else []) + ([b""] if end else []):
                    self.process.stdin.write(len(piece).to_bytes(4, "little") + piece)
                    self.process.stdin.flush()
                    self._answer()
            except (OSError, ValueError):
                self.close()
                raise LiveError(500, "TinyASR stopped") from None
            self.samples += len(pcm) // 2
            if end:
                self.close()
                print(f"[strata] stt: live text, {self.samples / 16000:.1f} s in {self.language} (setting {self.asked}; "
                      f"detector {self.sounds_like or '-'}), {len(self.text)} characters", flush=True)
            return self.text

    def close(self) -> None:
        """Any thread, any number of times."""
        if self.timer:
            self.timer.cancel()
        with LOCK:
            SESSIONS.pop(self.id, None)
        self.process.kill()
        self.process.wait()


LOCK = threading.Lock()
SESSIONS: dict[str, Session] = {}


def _start(language: str | None, names: str = "") -> Session:
    lang = transcribe.language_code(language) or "en"
    if not tinyasr.ready(lang):
        raise LiveError(409, f"no live text for {lang}")
    hint = transcribe.tiny_hint(lang)
    session = Session(lang, hint, transcribe.spoken_names(names, hint))
    with LOCK:
        SESSIONS[session.id] = session
        old = list(SESSIONS.values())[:-MAX_SESSIONS]
    for s in old:
        s.close()
    return session


def handle(request: dict) -> dict:
    """One request's answer; LiveError with the HTTP status when there is none."""
    try:
        pcm = base64.b64decode(request.get("audio") or "", validate=True)
    except (binascii.Error, TypeError, ValueError):
        raise LiveError(400, "audio is not base64") from None
    if len(pcm) % 2 or len(pcm) > MAX_PIECE:
        raise LiveError(400, "audio must be 16-bit samples, at most one minute")
    if request.get("id"):
        with LOCK:
            session = SESSIONS.get(str(request["id"]))
        if session is None:
            raise LiveError(404, "no such live session")
    else:
        session = _start(request.get("language"), request.get("names"))
    text = session.push(pcm, bool(request.get("end")))
    return {"id": session.id, "text": text, "language": session.language}
