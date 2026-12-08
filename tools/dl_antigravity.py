"""tools/dl_antigravity.py - Google's Antigravity CLI (`agy`) as a helper model for D.L. CLI.

Run in process as the built-in "antigravity" (mcp.json: {"builtin": "antigravity"}).  Two tools: `ask_easy` (a fast
model, Gemini 4 Hydrogen) and `ask_hard` (a stronger one, Gemini 4 Neon).  Each call runs one
`agy -p ... --output-format json` in a new empty folder with the agent "ray-helper", whose tool list is empty: the
helper cannot read files, run commands or browse, so everything it needs must be in the question.  The text goes to
Google's cloud; outside YOLO the registry shows the card first (mcp.json `ask`).  `agy` is signed in by the user
(`agy` in a terminal); there is no sign-in tool here.  The advisor (dl_advisor.py) asks through these tools too
when DL_ADVISOR_HELPER=antigravity.

Settings, read fresh on every call (profile or environment):
    DL_AGY_BIN          the program, default `agy` on PATH (then ~/.local/bin/agy)
    DL_AGY_EASY_MODEL   default gemini-4-hydrogen-low
    DL_AGY_HARD_MODEL   default gemini-4-neon-high
    DL_AGY_TIMEOUT      seconds a call may take, default 300
    DL_AGY_AGENTS_DIR   where agy reads agents, default ~/.gemini/config/agents (the agent file is written there
                        when it is missing; an existing one that allows tools is refused)
Measured 2026-12-08 on a 5-line JavaScript question (one run each, the agent's 6K-token start included):
hydrogen-low 18 s, neon-high 22 s, neon-medium 51 s; DeepSeek V4 Pro took 50-187 s on the advisor's briefs.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

try:
    from tools import dl_profile
except ImportError:
    import dl_profile

AGENT = "ray-helper"
AGENT_TEXT = """---
name: ray-helper
description: Text-only helper that answers questions from Ray, the local coding agent (no tools, no files).
disabled: true
tools: []
---

# Ray's helper

You answer one question from Ray, a smaller local coding agent, or from its supervisor program. You have no tools:
you cannot read files, run commands or browse. Everything you need is in the message; if it is not, say exactly
which file or output to look at next. Answer directly and concisely.
"""
EASY_MODEL = "gemini-4-hydrogen-low"
HARD_MODEL = "gemini-4-neon-high"
TIMEOUT = 300
MAX_PROMPT_BYTES = 120_000      # one argv string may hold 128 KiB on Linux
NOT_SIGNED_IN = ("Error: the Antigravity CLI is not signed in. Only the user can sign in: run `agy` in a terminal "
                 "and follow its sign-in. Do not try to sign in yourself.")

_ASK = {"type": "object", "properties": {
    "prompt": {"type": "string", "description": "The whole question with everything the helper needs: it cannot "
                                                "see your files, so paste the code, the error output and what you "
                                                "tried"},
    "instructions": {"type": "string", "description": "Optional: how to answer (role, form, length)"}},
    "required": ["prompt"]}
TOOLS = [
    {"name": "ask_easy", "description": "Ask a fast cloud model (Google Gemini 4 Hydrogen, through the Antigravity "
                                        "CLI) a quick question: an API detail, a small bug, a short review. About 20 s. "
                                        "It sees only the text you send.", "inputSchema": _ASK},
    {"name": "ask_hard", "description": "Ask a strong cloud model (Google Gemini 4 Neon, through the Antigravity CLI) "
                                        "a hard question: a bug you could not find, a design choice, a review of a "
                                        "plan or of finished code. 20-60 s or more. It sees only the text you send.",
     "inputSchema": _ASK},
]


class AgyError(Exception):
    pass


def program() -> str:
    exe = dl_profile.env("DL_AGY_BIN", "") or shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")
    if not (Path(exe).is_file() and os.access(exe, os.X_OK)) and not shutil.which(exe):
        raise AgyError(f"Error: the Antigravity CLI is not installed ({exe} not found).")
    return exe


def ensure_agent() -> None:
    """The no-tools agent agy runs the question with: written when missing, refused when it allows tools."""
    folder = Path(dl_profile.env("DL_AGY_AGENTS_DIR", "") or Path.home() / ".gemini" / "config" / "agents")
    path = folder / f"{AGENT}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(AGENT_TEXT, encoding="utf-8")
        return
    head = text.split("---", 2)[1] if text.startswith("---") and text.count("---") >= 2 else ""
    if not any(line.strip().replace(" ", "") == "tools:[]" for line in head.splitlines()):
        raise AgyError(f"Error: {path} gives the helper tools; it must say `tools: []` (nothing was sent).")


def _seconds(name: str, default: int) -> int:
    try:
        return max(10, int(float(dl_profile.env(name, str(default)))))
    except ValueError:
        return default


def ask(model: str, prompt: str, cancel=None) -> dict:
    """Run one question; the parsed JSON answer (response, duration_seconds, usage, ...).  Raises AgyError."""
    exe = program()
    ensure_agent()
    data = prompt.encode("utf-8")
    if len(data) > MAX_PROMPT_BYTES:
        prompt = data[:MAX_PROMPT_BYTES - 200].decode("utf-8", "ignore") + "\n\n[... cut: the question was too long]"
    limit = _seconds("DL_AGY_TIMEOUT", TIMEOUT)
    cmd = [exe, "-p", prompt, "--agent", AGENT, "--model", model, "--output-format", "json",
           "--print-timeout", f"{limit}s", "--sandbox", "--disable-slash-commands"]
    with tempfile.TemporaryDirectory(prefix="dl-agy-") as cwd:      # nothing of the workspace next to it
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True)
        except OSError as e:
            raise AgyError(f"Error: the Antigravity CLI did not start: {e}") from e
        box: dict = {}
        reader = threading.Thread(target=lambda: box.update(zip(("out", "err"), proc.communicate())), daemon=True)
        reader.start()
        end = time.monotonic() + limit + 30
        while reader.is_alive():
            reader.join(0.5)
            stop = cancel is not None and cancel.is_set()
            if reader.is_alive() and (stop or time.monotonic() > end):
                proc.kill()
                reader.join(5)
                raise AgyError("Error: stopped by the user." if stop else
                               f"Error: the Antigravity CLI gave no answer in {limit + 30} s.")
    out, err = box.get("out") or "", box.get("err") or ""
    try:
        res = json.loads(out.strip().splitlines()[-1] if out.strip() else "")
    except (ValueError, IndexError):
        res = None
    if not isinstance(res, dict):
        tail = (err.strip() or out.strip() or f"exit code {proc.returncode}").splitlines()[-1]
        if any(w in (err + out).lower() for w in ("sign in", "signin", "login", "log in", "unauthenticated",
                                                   "credentials")):
            raise AgyError(NOT_SIGNED_IN)
        raise AgyError(f"Error: the Antigravity CLI failed: {tail[:300]}")
    if res.get("status") != "SUCCESS" or not str(res.get("response") or "").strip():
        why = str(res.get("error") or res.get("finished_reason") or "no answer").strip()
        if any(w in why.lower() for w in ("sign in", "signin", "login", "log in", "unauthenticated")):
            raise AgyError(NOT_SIGNED_IN)
        raise AgyError(f"Error: the Antigravity CLI failed: {why.splitlines()[0][:300]}")
    return res


def call(tool: str, args: dict) -> str:
    if tool not in ("ask_easy", "ask_hard"):
        return f"Error: no tool {tool!r}"
    prompt = str((args or {}).get("prompt") or "").strip()
    if not prompt:
        return "Error: `prompt` is empty."
    rules = str((args or {}).get("instructions") or "").strip()
    if rules:
        prompt = f"## How to answer\n{rules}\n\n## The question\n{prompt}"
    model = (dl_profile.env("DL_AGY_EASY_MODEL", EASY_MODEL) if tool == "ask_easy"
             else dl_profile.env("DL_AGY_HARD_MODEL", HARD_MODEL))
    try:
        from tools import dl_mcp
    except ImportError:
        import dl_mcp
    try:
        res = ask(model, prompt, cancel=getattr(dl_mcp.CALL, "cancel", None))
    except AgyError as e:
        return str(e)
    # the tag first: a built-in's answer that starts with "Error" counts as a failed call (dl_mcp.BuiltinServer)
    return f"[model: {model}; {float(res.get('duration_seconds') or 0):.0f} s]\n\n{str(res['response']).strip()}"
