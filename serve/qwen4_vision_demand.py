"""Qwen4 pictures on demand (this fork; upstream starts the engine with --vision or without it, for good).

strata-q4-lite reads pictures only when it was started with `--vision Qwen4-35B-A3B-Vision.strata`, and the reader
keeps about 1.1 GiB of the card free for itself: on a 16 GB card that drops the packed int8 copies, and every chat then
writes about 19% slower (RX 7600 XT, 2026-12-07: 67.0 / 67.7 / 59.2 -> 54.5 / 53.2 / 47.5 tok/s).  The engine cannot
add the reader while it runs (its decode graphs capture the M-RoPE table's address at the first forward), so:

- the run config says `"vision_on_demand": "<Qwen4-35B-A3B-Vision.strata>"` (or {"model": ..., "device": ...,
  "max_pixels": ..., "idle_s": ...}) instead of putting --vision in "args";
- the server says it reads images (Service.has_vision), so clients send them;
- the first request with a picture restarts the engine with the reader (a few seconds; the conversation's prompt cache
  is lost, so that request reads its whole prompt);
- after `idle_s` (default 600) without a picture and with no request running, the engine is started again without
  it, lazy config or not: an engine that was loaded stays loaded, so the next request does not wait for a load and
  the web app does not show the model unloaded (2026-12-16; before, a lazy config left it unloaded).  An engine that
  is not loaded (unloaded meanwhile) stays unloaded and loads without the reader at the next request.

The engine program must answer vision=1 to --features (qwen4_kind.engine_reads_pictures); otherwise nothing here
applies and a picture gets the usual refusal."""
from __future__ import annotations

import threading
import time

from serve import qwen4_family, qwen4_kind

DEFAULT_IDLE_S = 600.0
CHECK_EVERY_S = 30.0
VISION_FLAGS = qwen4_family.STRATA_VISION_FLAGS        # ("--vision", "--vision-device", "--vision-max-pixels")


def _setting(engine) -> dict | None:
    if getattr(engine, "q4s_engine", False) is not True:
        return None
    v = (getattr(engine, "cfg", None) or {}).get("vision_on_demand")
    if not v:
        return None
    return {"model": v} if isinstance(v, str) else dict(v)


def demand_args(engine) -> list[str] | None:
    """The engine flags that add the picture reader, or None: not Qwen4 on strata-q4-lite, no vision_on_demand in its
    config, or an engine program without the reader."""
    s = _setting(engine)
    if not s or not s.get("model"):
        return None
    exe = (getattr(engine, "spawn", None) or (None,))[0]
    if not qwen4_kind.engine_reads_pictures(exe, getattr(engine, "cfg", None)):
        return None
    args = ["--vision", str(s["model"])]
    if s.get("device") is not None:
        args += ["--vision-device", str(s["device"])]
    if s.get("max_pixels") is not None:
        args += ["--vision-max-pixels", str(s["max_pixels"])]
    return args


def idle_s(engine) -> float:
    s = _setting(engine) or {}
    try:
        return float(s.get("idle_s", DEFAULT_IDLE_S))
    except (TypeError, ValueError):
        return DEFAULT_IDLE_S


def without_vision(args: list[str]) -> list[str]:
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a in VISION_FLAGS:
            skip = True
            continue
        out.append(a)
    return out


def pictures_on(engine) -> bool:
    """Whether the engine's start command has the reader (what it runs with, or will load with)."""
    spawn = getattr(engine, "spawn", None)
    return bool(spawn) and "--vision" in spawn[1]


def _set_args(engine, args: list[str]) -> None:
    exe, _old, *rest = engine.spawn
    engine.spawn = (exe, list(args), *rest)


def turn_on(svc) -> bool:
    """Start the engine with the picture reader (the caller holds svc.fifo).  False: nothing to do (already on, or no
    vision_on_demand)."""
    engine = svc.engine
    extra = demand_args(engine)
    if extra is None or (pictures_on(engine) and (getattr(engine, "info", None) or {}).get("images") == 1):
        return False
    t0 = time.time()
    _set_args(engine, without_vision(engine.spawn[1]) + extra)
    if svc.loaded():
        engine.unload()
    svc.ensure_loaded()
    print(f"[strata] images: a picture came, so the engine started again with its picture reader "
          f"({time.time() - t0:.1f} s); it goes back without it after {idle_s(engine):g} s without a picture", flush=True)
    start_idle_thread(svc)
    return True


def idle_down(svc, now: float | None = None) -> str:
    """Take the reader away after idle_s without a picture: "down", "busy" (a picture was recent, or a request is
    running or waiting) or "nothing"."""
    engine = svc.engine
    if _setting(engine) is None or not pictures_on(engine):
        return "nothing"
    now = time.time() if now is None else now
    if now - getattr(svc, "last_image_at", 0.0) < idle_s(engine):
        return "busy"
    if not svc.fifo.acquire(blocking=False):
        return "busy"
    try:
        with svc.status_lock:
            if svc.status.get("busy") or svc.status.get("queued"):
                return "busy"
        _set_args(engine, without_vision(engine.spawn[1]))
        if svc.loaded():
            engine.unload()
            svc.ensure_loaded()
        how = "started again" if svc.loaded() else "unloaded; the next request loads it"
        print(f"[strata] images: no picture for {idle_s(engine):g} s: the engine {how} without its picture reader",
              flush=True)
        return "down"
    finally:
        svc.fifo.release()


def start_idle_thread(svc) -> None:
    """One thread per service, started with the first picture; it follows svc.engine (a model switch changes it)."""
    if getattr(svc, "_q4_vision_idle_thread", None) is not None:
        return

    def loop():
        while True:
            time.sleep(CHECK_EVERY_S)
            try:
                idle_down(svc)
            except Exception as e:                 # tried again at the next check; the thread keeps running
                print(f"[strata] images: taking the idle picture reader away: {e}", flush=True)

    t = threading.Thread(target=loop, daemon=True, name="q4-vision-idle")
    svc._q4_vision_idle_thread = t
    t.start()


# ---- answered pictures become a note (config "answered_pictures": "note") ----
# strata-q4-lite reuses no cached prompt and runs no MTP for a request with a picture in it (upstream main 209be8e61,
# q4_serve.hpp: "No prefix reuse, no MTP for such a request"), and a picture stays in every later request of its
# conversation: each later message read the whole conversation again (2026-12-07: a follow-up reused 0 of 337 tokens).
# With the setting, a picture the model has already answered (an assistant message comes after it) is sent as a short
# note instead, so the next requests are text again.  The newest pictures - those after the last assistant message -
# are always sent.

ANSWERED_NOTE = ("[a picture was here; the answer above was about it. It is no longer sent to the model: to ask more "
                 "about it, attach it again]")


def notes_answered(engine) -> bool:
    return getattr(engine, "q4s_engine", False) is True and \
        str((getattr(engine, "cfg", None) or {}).get("answered_pictures") or "").lower() == "note"


def note_answered_pictures(messages: list) -> tuple[list, int]:
    """-> (messages with every picture before the last assistant message swapped for ANSWERED_NOTE, how many).  The
    messages given are not changed; one with a swapped picture is a copy."""
    last = max((i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "assistant"), default=-1)
    out, n = [], 0
    for i, m in enumerate(messages):
        content = m.get("content") if isinstance(m, dict) else None
        if i < last and isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "image" for c in content):
            new = []
            for c in content:
                if isinstance(c, dict) and c.get("type") == "image":
                    new.append({"type": "text", "text": ANSWERED_NOTE})
                    n += 1
                else:
                    new.append(c)
            m = {**m, "content": new}
        out.append(m)
    return out, n
