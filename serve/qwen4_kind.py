"""Qwen Qwen4-35B-A3B in serve, as far as this fork runs it: a .strata build (Compact, Balanced, Ultra) on the standalone engine `strata-q4-lite --serve`, behind
the line protocol the other engines speak (Ling's GEN keys plus min_p and the penalties; no logprobs, no logit bias, no pictures yet).  Its chat protocol is
serve/qwen4_dialect.py.

The names are upstream's serve/qwen4_kind.py (v0.2.28), so a later port finds them.  Copied unchanged: is_qwen4, _without, is_strata_q4_exe, REFUSED, refuse and
effort_default (their qwen4_family is serve/qwen4_family.py here).  Shortened, because upstream's read strata_control.qwen4_family's install checks, which this
fork does not have:

* strata_engine_args: the config's own flags that the engine takes, then the draft layer.  Upstream also merges the options a person set by hand in its app,
  checks each flag against the installed engine component, and adds Loop, the parallel slots and a Windows display card's VRAM reserve.  None of these exist
  here, so a config names its flags itself; the engine a config names here is built from upstream v0.2.28 with the local fixes and takes STRATA_SERVE_FLAGS.
* is_strata_build: a Qwen4 config whose engine program is strata-q4-lite.  Upstream reads the build (Compact, Balanced, Ultra) from its table.

Pictures (upstream main 209be8e61): `--vision <Vision.strata>` in a config's args reaches the engine only when `strata-q4-lite --features` says vision=1
(features, engine_reads_pictures: copied unchanged, with this fork's serve.childenv for upstream's strata_control.childenv); the request's pictures are
`image=<path>` keys (serve/service.py, serve/engine.py).  Upstream also asks its build table (vision_ready); this fork's engine says it itself.

Not ported: the GGUF route (Qwen4 on the Strata engine program: extra_args, split_config), Loop and the parallel slots.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from serve import qwen4_family

ARCH = "qwen4exp_q4_lite"
REFERENCE = "component:strata-q4-lite"
#: run config keys this module turns into flags: removed from the config the generic start sees
CONFIG_KEYS = ("qwen4_mtp", "qwen4_mtp_mode", "qwen4_loop")
#: flags the engine takes that this fork leaves out of a start: the parallel slots (upstream passes them only where it offers parallel requests, never for a
#: .strata build: its STRATA_BUILD_FLAG_READY["parallel"] is False) and Loop (upstream passes it only with a Loop file; not ported)
NOT_PORTED_FLAGS = ("--parallel", "--batch", "--slots", "--loop-adapter", "--loop-passes", "--loop", "--loop-file", "--loop-coda")

NO_IMAGES_NOTE = ("Qwen4-35B-A3B: this engine does not read images yet (no images=1 in its --info --kv line), so it starts without the picture reader; "
                  "update Strata to get pictures")
NO_IMAGES_REPLY = ("this Qwen4-35B-A3B engine does not read images; send the text of the picture, or update Strata (an engine that reads images says images=1 at its start)")
_FEATURES: dict = {}


def is_qwen4(cfg) -> bool:
    """The run config is Qwen4-35B-A3B's: its arch, or its engine reference."""
    if not isinstance(cfg, dict):
        return False
    exe = str(cfg.get("exe") or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    ref = cfg.get("exe")                                  # "component:strata-q4-lite" (the GGUF build) or "component:strata-q4-lite/strata-q4-lite" (a .strata build)
    return cfg.get("arch") == ARCH or ref == REFERENCE or (isinstance(ref, str) and ref.startswith(REFERENCE + "/")) or exe.startswith("strata-q4-lite")


def _without(args: list, flags: tuple) -> list:
    out, i = [], 0
    while i < len(args):
        if args[i] in flags:
            i += 2 if i + 1 < len(args) and not str(args[i + 1]).startswith("--") else 1
            continue
        out.append(args[i])
        i += 1
    return out


def parse_features(text: str) -> dict:
    """The `key=value` words of the engine's `--features` line (`features vision=1 mtp=1 ...`); {} when there is none."""
    for line in str(text or "").splitlines():
        if line.startswith("features "):
            return dict(p.split("=", 1) for p in line.split()[1:] if "=" in p)
    return {}


def features(exe: str | None, cfg: dict | None = None, timeout: float = 15.0) -> dict | None:
    """What the standalone engine says it can do: `exe --features` (no model, no card).  None when it cannot be asked: an engine older than the question exits 2 (unknown option) and a failure
    of any kind is the same answer, so the caller starts without the feature and never refuses a load.  Asked once per program file."""
    import subprocess
    if not exe or not Path(str(exe)).is_file():
        return None
    try:
        st = Path(str(exe)).stat()
        key = (str(exe), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    if key in _FEATURES:
        return _FEATURES[key]
    from serve.childenv import quiet_crash_env
    env = quiet_crash_env(dict(os.environ))
    dirs = [d for d in ((cfg or {}).get("lib_dirs") or []) if Path(d).is_dir()]
    if dirs:
        var = "PATH" if os.name == "nt" else ("DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH")
        env[var] = os.pathsep.join(dirs + ([env[var]] if env.get(var) else []))
    try:
        done = subprocess.run([str(exe), "--features"], capture_output=True, text=True, errors="replace", timeout=timeout, env=env, cwd=str(Path(str(exe)).parent))
        found = parse_features(done.stdout) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        found = None
    _FEATURES[key] = found or None
    return _FEATURES[key]


def engine_reads_pictures(exe: str | None, cfg: dict | None = None) -> bool:
    """The standalone engine says it reads pictures (`--features`: vision=1).  An older engine (no such flag) and an engine that cannot be asked: False."""
    return str((features(exe, cfg) or {}).get("vision")) == "1"


def is_strata_q4_exe(exe) -> bool:
    """The program is the standalone `strata-q4-lite` (the .strata builds' engine), not the Strata engine program that runs the GGUF build."""
    return str(exe or "").replace("\\", "/").rsplit("/", 1)[-1].lower().startswith("strata-q4-lite")


def picture_prompt_tokens(n_ids: int, last: dict, sampling: dict | None) -> int:
    """A picture request's prompt as the engine read it: strata-q4-lite (and strata-hy4) expand each <|image_pad|> into
    the picture's rows and say the whole length in DONE's prompt field, so the usage counts them (a 640x400 picture is 260
    rows, not 1).  Every other request: the server's own count, as before."""
    if not (sampling or {}).get("strata_hy4_images"):
        return n_ids
    try:
        return max(n_ids, int(last.get("prompt_tokens") or 0))
    except (TypeError, ValueError):
        return n_ids


def is_strata_build(cfg: dict | None) -> bool:
    """The run config is a Qwen4 .strata build that runs on strata-q4-lite (shortened, see the module's note: here the engine program says it)."""
    return is_qwen4(cfg) and is_strata_q4_exe((cfg or {}).get("exe"))


def strata_engine_args(cfg: dict, exe: str | None = None, *, announce: bool = True) -> list[str]:
    """The arguments of a `strata-q4-lite --serve` start (shortened, see the module's note): the config's flags that the engine takes
    (qwen4_family.STRATA_SERVE_FLAGS less NOT_PORTED_FLAGS), the ones it accepts and ignores left out quietly, any other flag left out with one line (the
    engine would end the start with exit 2), then the draft layer from the config's `qwen4_mtp`: `--mtp FILE --spec 2`, upstream's mtp_engine_args for a
    .strata build.  The draft layer is left out when `qwen4_mtp_mode` is off (also an --mtp of the arguments) or the file is not there."""
    args = [str(a) for a in cfg.get("args") or []]
    wants_pictures = "--vision" in args
    pictures_ok = bool(wants_pictures and engine_reads_pictures(exe or cfg.get("exe"), cfg))
    if wants_pictures and not pictures_ok and announce:
        print(f"[strata] {NO_IMAGES_NOTE}", flush=True)                 # the model loads and answers text: one line, never a refused start
    known = {k: v for k, v in qwen4_family.STRATA_SERVE_FLAGS.items()
             if k not in NOT_PORTED_FLAGS and (k not in qwen4_family.STRATA_VISION_FLAGS or pictures_ok)}
    out, dropped, i = [], [], 0
    while i < len(args):
        a = args[i]
        if a in known:
            out.append(a)
            if known[a] and i + 1 < len(args):
                out.append(args[i + 1])
                i += 1
        elif a.startswith("--"):
            if a not in qwen4_family.STRATA_SERVE_IGNORED:
                dropped.append(a)
            if i + 1 < len(args) and not str(args[i + 1]).startswith("--"):
                i += 1
        else:
            out.append(a)                                       # a stray value stays where it was
        i += 1
    if dropped and announce:
        print(f"[strata] Qwen4-35B-A3B: the engine does not take {', '.join(sorted(set(dropped)))}, so they are left out of its start", flush=True)
    mtp = cfg.get(qwen4_family.MTP_CONFIG_KEY)
    if str(cfg.get(qwen4_family.MTP_MODE_KEY) or "auto").lower() == "off":   # the draft layer is OFF: authoritative over an --mtp / --spec in the arguments
        out = _without(out, ("--mtp", "--spec", "--spec-min-p", "--batch-mtp"))
    elif mtp and "--mtp" not in out:
        if Path(str(mtp)).is_file():                            # the engine takes `--mtp <MTP.strata> --spec 2`
            out += ["--mtp", str(mtp), *qwen4_family.STRATA_SPEC_ARGS]
        elif announce:
            print(f"[strata] Qwen4-35B-A3B: the draft layer file {mtp} is not there, so the model starts without it", flush=True)
    return out


REFUSED = {"logprobs": "logprobs: not supported by the Qwen4-35B-A3B engine yet", "logit_bias": "logit_bias: not supported by the Qwen4-35B-A3B engine yet"}


def refuse(engine, req: dict) -> None:
    """A request for something the strata-q4-lite engine cannot do is a 400 with the reason, never a silent difference in the answer (min_p and the penalties are fine: it takes them)."""
    if getattr(engine, "q4s_engine", False) is not True:
        return
    from serve.shape_families import top_logprobs
    if top_logprobs(req) is not None:
        raise ValueError(REFUSED["logprobs"])
    if isinstance(req, dict) and req.get("logit_bias"):
        raise ValueError(REFUSED["logit_bias"])


def effort_default(cfg: dict) -> str | None:
    """The thinking level of requests that name none, as the config's `reasoning_effort` words: the config's own `reasoning_effort` when it has one (it wins), else the `effort` key through
    qwen4_family.EFFORT_TEMPLATE_VALUE (None there = the level word itself; off is "none"), else the plain `thinking` switch (on = high, off = none).  None when nothing is set."""
    if cfg.get("reasoning_effort") not in (None, ""):
        return None
    level = qwen4_family.effort_of(cfg.get(qwen4_family.EFFORT_CONFIG_KEY)) or qwen4_family.effort_of(cfg.get("thinking"))
    if level is None:
        return None
    if level == "off":
        return "none"                                          # the config's reasoning_effort words (http_api.clean_shared_defaults) say none; qwen4_dialect.EFFORT turns it into enable_thinking=False
    mapped = qwen4_family.EFFORT_TEMPLATE_VALUE.get(level)
    return str(mapped) if mapped else level
