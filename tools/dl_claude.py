"""tools/dl_claude.py - Claude (Anthropic) through the Claude Code CLI as a helper model for D.L. CLI.

Run in process as the built-in "claude" (mcp.json: {"builtin": "claude"}).  Two tools: `ask_easy` (Claude Sonnet 5.5,
low effort) and `ask_hard` (Claude Opus 5.5, high effort).  Each call runs one `claude -p` in a new empty folder with
every tool off (`--tools ""`), no MCP servers (`--strict-mcp-config`), no user or local settings (so no hooks), no
saved session, and the question on stdin: Claude cannot read files, run commands or browse, and sees only the text
sent.  The text goes to Anthropic under the user's Claude subscription; outside YOLO the registry shows the card first
(mcp.json `ask`).  The CLI is signed in by the user: a year-long token from `claude setup-token`, kept as
CLAUDE_CODE_OAUTH_TOKEN in ~/.config/dl-ai/secrets.env (the daemon loads it), or the CLI's own login.  There is no
sign-in tool here.  The advisor (dl_advisor.py) asks through these tools too when DL_ADVISOR_HELPER lists claude.

Settings, read fresh on every call (profile or environment):
    DL_CLAUDE_BIN           the program, default `claude` on PATH (then ~/.local/bin/claude)
    DL_CLAUDE_EASY_MODEL    default claude-sonnet-5-5      DL_CLAUDE_EASY_EFFORT  default low
    DL_CLAUDE_HARD_MODEL    default claude-opus-5-5        DL_CLAUDE_HARD_EFFORT  default high
    DL_CLAUDE_TIMEOUT       seconds a call may take, default 300
Measured 2026-12-08 on a 5-line JavaScript question (one run each): Sonnet low 3.2 s, Sonnet medium 3.0 s, Opus high
4.5 s; all three named the bug.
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

EASY = ("claude-sonnet-5-5", "low")
HARD = ("claude-opus-5-5", "high")
TIMEOUT = 300
BASE = ("You answer one question from Ray, a smaller local coding agent, or from its supervisor program. You have no "
        "tools: you cannot read files, run commands or browse. Everything you need is in the message; if it is not, "
        "say exactly which file or output to look at next. Answer directly and concisely.")
NOT_SIGNED_IN = ("Error: the Claude Code CLI is not signed in. Only the user can sign in: run `claude setup-token` in a "
                 "terminal and put the token in ~/.config/dl-ai/secrets.env as CLAUDE_CODE_OAUTH_TOKEN. Do not try to "
                 "sign in yourself.")
SIGNED_OUT = ("not logged in", "please run /login", "invalid api key", "oauth token", "authentication", "401")

_ASK = {"type": "object", "properties": {
    "prompt": {"type": "string", "description": "The whole question with everything Claude needs: it cannot see "
                                                "your files, so paste the code, the error output and what you tried"},
    "instructions": {"type": "string", "description": "Optional: how to answer (role, form, length)"}},
    "required": ["prompt"]}
TOOLS = [
    {"name": "ask_easy", "description": "Ask Claude Sonnet 5.5 (Anthropic, through the Claude Code CLI) a quick "
                                        "question: an API detail, a small bug, a short review. A few seconds. It sees "
                                        "only the text you send.", "inputSchema": _ASK},
    {"name": "ask_hard", "description": "Ask Claude Opus 5.5 (Anthropic, through the Claude Code CLI, high effort) a "
                                        "hard question: a bug you could not find, a design choice, a review of a plan "
                                        "or of finished code. It sees only the text you send.", "inputSchema": _ASK},
]


class ClaudeError(Exception):
    pass


def program() -> str:
    exe = (dl_profile.env("DL_CLAUDE_BIN", "") or shutil.which("claude")
           or str(Path.home() / ".local" / "bin" / "claude"))
    if not (Path(exe).is_file() and os.access(exe, os.X_OK)) and not shutil.which(exe):
        raise ClaudeError(f"Error: the Claude Code CLI is not installed ({exe} not found).")
    return exe


def _seconds(name: str, default: int) -> int:
    try:
        return max(10, int(float(dl_profile.env(name, str(default)))))
    except ValueError:
        return default


def ask(model: str, effort: str, prompt: str, instructions: str = "", cancel=None) -> dict:
    """Run one question; the parsed JSON answer (result, duration_ms, usage, ...).  Raises ClaudeError."""
    exe = program()
    limit = _seconds("DL_CLAUDE_TIMEOUT", TIMEOUT)
    system = BASE + (f"\n\nHow to answer:\n{instructions}" if instructions else "")
    cmd = [exe, "-p", "--model", model, "--effort", effort, "--tools", "", "--strict-mcp-config",
           "--setting-sources", "project", "--no-session-persistence", "--output-format", "json",
           "--system-prompt", system]
    with tempfile.TemporaryDirectory(prefix="dl-claude-") as cwd:   # nothing of the workspace next to it
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True)
        except OSError as e:
            raise ClaudeError(f"Error: the Claude Code CLI did not start: {e}") from e
        box: dict = {}
        reader = threading.Thread(target=lambda: box.update(zip(("out", "err"), proc.communicate(prompt))),
                                  daemon=True)
        reader.start()
        end = time.monotonic() + limit
        while reader.is_alive():
            reader.join(0.5)
            stop = cancel is not None and cancel.is_set()
            if reader.is_alive() and (stop or time.monotonic() > end):
                proc.kill()
                reader.join(5)
                raise ClaudeError("Error: stopped by the user." if stop else
                                  f"Error: the Claude Code CLI gave no answer in {limit} s.")
    out, err = box.get("out") or "", box.get("err") or ""
    try:
        res = json.loads(out.strip().splitlines()[-1] if out.strip() else "")
    except (ValueError, IndexError):
        res = None
    if not isinstance(res, dict):
        text = (err.strip() or out.strip() or f"exit code {proc.returncode}")
        if any(w in text.lower() for w in SIGNED_OUT):
            raise ClaudeError(NOT_SIGNED_IN)
        raise ClaudeError(f"Error: the Claude Code CLI failed: {text.splitlines()[-1][:300]}")
    answer = str(res.get("result") or "").strip()
    if res.get("is_error") or proc.returncode not in (0, None) or not answer:
        why = answer or str(res.get("terminal_reason") or "no answer")
        if any(w in why.lower() for w in SIGNED_OUT):
            raise ClaudeError(NOT_SIGNED_IN)
        raise ClaudeError(f"Error: the Claude Code CLI failed: {why.splitlines()[0][:300]}")
    return res


def call(tool: str, args: dict) -> str:
    if tool not in ("ask_easy", "ask_hard"):
        return f"Error: no tool {tool!r}"
    prompt = str((args or {}).get("prompt") or "").strip()
    if not prompt:
        return "Error: `prompt` is empty."
    if tool == "ask_easy":
        model = dl_profile.env("DL_CLAUDE_EASY_MODEL", EASY[0])
        effort = dl_profile.env("DL_CLAUDE_EASY_EFFORT", EASY[1])
    else:
        model = dl_profile.env("DL_CLAUDE_HARD_MODEL", HARD[0])
        effort = dl_profile.env("DL_CLAUDE_HARD_EFFORT", HARD[1])
    try:
        from tools import dl_mcp
    except ImportError:
        import dl_mcp
    try:
        res = ask(model, effort, prompt, str((args or {}).get("instructions") or "").strip(),
                  cancel=getattr(dl_mcp.CALL, "cancel", None))
    except ClaudeError as e:
        return str(e)
    secs = float(res.get("duration_ms") or 0) / 1000
    # the tag first: a built-in's answer that starts with "Error" counts as a failed call (dl_mcp.BuiltinServer)
    return f"[model: {model} {effort}; {secs:.0f} s]\n\n{str(res['result']).strip()}"
