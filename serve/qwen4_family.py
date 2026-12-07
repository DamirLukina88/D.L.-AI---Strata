"""What serve needs from upstream's strata_control/qwen4_family.py (this fork has no strata_control; serve/shape_families.py is the same kind of cut for Hy4 and
Inkling): the flags `strata-q4-lite --serve` takes, the draft layer's config keys and depth, and the effort words.  Same names and values as upstream v0.2.28,
copied unchanged; `--elastic` in STRATA_SERVE_FLAGS is the local fix of branch qwen4-local-fixes-0228 (a7436c5b4, not upstream's); `--prompt-cache`,
`--ckpt-ram-mib` and `--prompt-cache-every` are this fork's prompt checkpoints (engine branch qwen4-ckpt, 2026-12-06), `--ckpt-dir`, `--ckpt-disk-mib`,
`--ckpt-disk-idle-ms` and `--ckpt-disk-min` its checkpoints on disk (engine branch qwen4-ckpt-disk, 2026-12-07; they need `--prompt-cache N`): only a config whose
engine has them may carry them.
The picture flags (`--vision`, `--vision-device`, `--vision-max-pixels`, STRATA_VISION_FLAGS) are upstream main's (209be8e61): serve passes them only when the
engine says vision=1 to `--features` (serve/qwen4_kind.engine_reads_pictures).

Not here: the install checks (which flags the installed engine component takes, the build table, the fit rule qwen4_fit.py), Loop and the parallel slots.
serve/qwen4_kind.py says what that leaves out of a start.
"""
from __future__ import annotations

MTP_MODE_KEY = "qwen4_mtp_mode"       # the run config's word next to the path: "auto" (also when absent) or "on"; no path = off

MTP_CONFIG_KEY = "qwen4_mtp"          # the run config's path of the sidecar (serve turns it into the engine's flags; like Ling's `ling32_mtp`)

STRATA_SPEC_ARGS = ["--spec", "2"]            # with --mtp <MTP.strata> on a strata build: K = 2, what the lanes measured (Q4-CORE #53/#56: A6000 Compact 1.35x, R9700 1.59x, 3060 1.08-1.12x); the engine raises the VRAM reserve to 1000 MiB by itself
STRATA_SERVE_FLAGS = {"--model": 1, "--native": 1, "--ple-gguf": 1, "--max-ctx": 1, "--max-context": 1, "--device": 1, "--gpu": 1, "--chunk": 1, "--max-tokens": 1, "--eos": 1,
                      "--vision": 1, "--vision-device": 1, "--vision-max-pixels": 1,
                      "--vram-budget": 1, "--vram-reserve": 1, "--embed-host": 1, "--mtp": 1, "--spec": 1, "--loop-adapter": 1, "--loop-passes": 1, "--loop": 1, "--loop-file": 1, "--loop-coda": 1, "--kv": 1, "--parallel": 1, "--batch": 1, "--slots": 1, "--elastic": 1,
                      "--prompt-cache": 1, "--ckpt-ram-mib": 1, "--prompt-cache-every": 1,
                      "--ckpt-dir": 1, "--ckpt-disk-mib": 1, "--ckpt-disk-idle-ms": 1, "--ckpt-disk-min": 1}      # the Loop flags: only with a Loop ready for the build (serve strips them otherwise)
#: the picture flags of the standalone engine (0.2.28): passed only when `strata-q4-lite --features` says vision=1 (serve/qwen4_kind.engine_reads_pictures)
STRATA_VISION_FLAGS = ("--vision", "--vision-device", "--vision-max-pixels")
STRATA_SERVE_IGNORED = frozenset({"--vision", "--vision-device", "--vision-max-pixels", "--loop-direct-t1", "--spec-min-p", "--conversation-cache-mib",
                                  "--ple-io", "--threads", "--logits-rows", "--kv-init", "--tail-role-token", "--session-save-reclaim", "--no-mmap", "--ple-ram"})

EFFORTS = ("off", "low", "high", "xhigh")
DEFAULT_EFFORT = "high"                      # the model's own default (the template defaults to high; every one of the owner's BF16 evals ran high; Q4-INTAKE 2026-12-04).  Off and Low stay in the menu.
EFFORT_CONFIG_KEY = "effort"
EFFORT_TEMPLATE_VALUE: dict = {"off": "off", "low": "low", "high": "high", "xhigh": "xhigh"}   # the template writes `Reasoning effort is set to <word>.`; off also means enable_thinking=false (serve/qwen4_dialect.py)
EFFORT_FROM_THINKING = {"off": "off", "on": "high"}


def effort_of(word) -> str | None:
    """A person's word (case, "x-high", "extra high", thinking on / off, true / false) as one of EFFORTS, None for anything else."""
    w = str(word if word is not None else "").strip().lower().replace("_", "-").replace(" ", "-")
    w = {"x-high": "xhigh", "extra-high": "xhigh", "extrahigh": "xhigh", "none": "off", "false": "off", "true": "on", "medium": None}.get(w, w)
    if w in EFFORTS:
        return w
    return EFFORT_FROM_THINKING.get(w)
