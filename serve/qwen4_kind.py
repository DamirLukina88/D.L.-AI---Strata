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

Not ported: the GGUF route (Qwen4 on the Strata engine program: extra_args, split_config), pictures, Loop and the parallel slots.
"""

from __future__ import annotations

from pathlib import Path

from serve import qwen4_family

ARCH = "qwen4exp_q4_lite"
REFERENCE = "component:strata-q4-lite"
#: run config keys this module turns into flags: removed from the config the generic start sees
CONFIG_KEYS = ("qwen4_mtp", "qwen4_mtp_mode", "qwen4_loop")
#: flags the engine takes that this fork leaves out of a start: the parallel slots (upstream passes them only where it offers parallel requests, never for a
#: .strata build: its STRATA_BUILD_FLAG_READY["parallel"] is False) and Loop (upstream passes it only with a Loop file; not ported)
NOT_PORTED_FLAGS = ("--parallel", "--batch", "--slots", "--loop-adapter", "--loop-passes", "--loop", "--loop-file", "--loop-coda")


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


def is_strata_q4_exe(exe) -> bool:
    """The program is the standalone `strata-q4-lite` (the .strata builds' engine), not the Strata engine program that runs the GGUF build."""
    return str(exe or "").replace("\\", "/").rsplit("/", 1)[-1].lower().startswith("strata-q4-lite")


def is_strata_build(cfg: dict | None) -> bool:
    """The run config is a Qwen4 .strata build that runs on strata-q4-lite (shortened, see the module's note: here the engine program says it)."""
    return is_qwen4(cfg) and is_strata_q4_exe((cfg or {}).get("exe"))


def strata_engine_args(cfg: dict, exe: str | None = None, *, announce: bool = True) -> list[str]:
    """The arguments of a `strata-q4-lite --serve` start (shortened, see the module's note): the config's flags that the engine takes
    (qwen4_family.STRATA_SERVE_FLAGS less NOT_PORTED_FLAGS), the ones it accepts and ignores left out quietly, any other flag left out with one line (the
    engine would end the start with exit 2), then the draft layer from the config's `qwen4_mtp`: `--mtp FILE --spec 2`, upstream's mtp_engine_args for a
    .strata build.  The draft layer is left out when `qwen4_mtp_mode` is off (also an --mtp of the arguments) or the file is not there."""
    args = [str(a) for a in cfg.get("args") or []]
    known = {k: v for k, v in qwen4_family.STRATA_SERVE_FLAGS.items() if k not in NOT_PORTED_FLAGS}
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
