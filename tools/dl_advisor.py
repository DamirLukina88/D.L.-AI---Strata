#!/usr/bin/env python3
"""The DeepSeek helper: when Ray stays stuck on one problem, D.L. CLI (not the model) asks DeepSeek for a diagnosis and
hands the answer to Ray as advice; Ray keeps doing the work locally.

Opt-in with DL_ADVISOR=1 (off by default, so the default path is unchanged).  It asks only after the auto thinking
level is already on high (or the effort is fixed), when one of these holds:

  * the same failure (the first FAIL / Error / Traceback line of a result) came back DL_ADVISOR_REPEATS times (3);
  * DL_ADVISOR_STALL rounds (12) passed without progress (a check with fewer failures than before, or none) and at
    least 3 results in them failed;
  * Ray was raised for a thinking loop or a repeated call twice.

Models (the user's choice, 2026-11-14): the first consult on a problem uses V4.1 Flash (cheap); when Ray is still
stuck on it after Flash's advice, the next consult uses V4 Pro.  A finished Plan Mode plan is reviewed once by Pro
before the Execute card (review_plan; DL_ADVISOR_PLAN_REVIEW=0 turns that off).
A run that started from an approved plan gets a final review by Pro when the agent says it is done (final_review,
called from dl_cli.finish_checks): bugs and unmet plan requirements send it back, and the review repeats after the
fixes, up to DL_ADVISOR_FINAL_MAX rounds (5); it stops early when nothing changed since the last review.
DL_ADVISOR_FINAL=0 turns that off.  These reviews have their own budget.
Limits: DL_ADVISOR_MAX consults per request (3), at most DL_ADVISOR_PRO_MAX of them Pro (1), DL_ADVISOR_COOLDOWN
rounds between them (10; 6 before the Pro follow-up), one Flash consult per failure.
The question goes through Ray's MCP registry (deepseek__deepseek_reason): its credential filter applies, and outside
YOLO the usual DeepSeek approval card is shown.  The brief holds the request, the failing output, the code diff of this
request and a one-line list of what was tried - never memory-store files.  Every consult is logged to
~/.local/state/dl-ai/advisor.jsonl with whether progress followed.  Standard library only.

Antigravity first (the user's choice, 2026-12-08: DeepSeek Pro took 50-187 s a consult): with
DL_ADVISOR_HELPER=antigravity every consult goes to the antigravity built-in (dl_antigravity.py, Google's `agy`) first:
the Flash-level consults to ask_easy (Gemini 4 Hydrogen), the Pro-level ones (the follow-up, plan review, final review)
to ask_hard (Gemini 4 Neon).  Its own card outside YOLO, none in YOLO.  When it is not in the catalogue or the call
fails, the same consult goes to DeepSeek as before; a refused card is not retried there.  A sign-in or quota failure
pauses Antigravity for DL_ADVISOR_PAUSE_S, so the next consults go straight to DeepSeek.  Default: deepseek (unchanged).

Claude too (the user's choice, 2026-12-08): DL_ADVISOR_HELPER is an order of helpers, e.g. "antigravity,claude,deepseek"
(Gemini, then Claude through the claude built-in, dl_claude.py, then DeepSeek; DeepSeek is always last).  Each one
that fails hands the same consult to the next.  With DL_ADVISOR_AUDITOR=claude, Plan Mode's two reviews have a second
stage: the plan review by the first helper (Neon) is audited by Claude Opus together with the first notes, and Ray
gets both in one note; the final review runs with the first helper each round until it passes, then Claude Opus
reviews too and sends Ray back while it finds problems (DL_ADVISOR_FINAL_MAX rounds in all).  An auditor that fails
hands over to DeepSeek; when the first stage was already answered by the auditor, DeepSeek audits instead.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

try:
    from tools import dl_profile
except ImportError:
    import dl_profile

TOOL = "deepseek__deepseek_reason"
AG_EASY, AG_HARD = "antigravity__ask_easy", "antigravity__ask_hard"
BUILTIN_HELPERS = ("antigravity", "claude")              # built-in servers with ask_easy / ask_hard
WHO = {"antigravity": "Antigravity", "claude": "Claude", "deepseek": "DeepSeek"}
HARD_NAME = {"antigravity": "Antigravity (Neon)", "claude": "Claude (Opus)", "deepseek": "DeepSeek Pro"}
FLASH = "auto"             # the newest Flash model (deepseek_mcp.model_ladder), stepping down if it is unavailable
PRO = "deepseek-v4-pro"
LOG = Path(os.environ.get("DL_ADVISOR_LOG") or Path.home() / ".local" / "state" / "dl-ai" / "advisor.jsonl")
BRIEF_MAX = 24000          # characters (about 6-8k tokens)
FAIL_LINE = re.compile(r"^.*\b(FAIL(?:ED)?|Error|Exception|Traceback|AssertionError|not ok)\b.*$", re.M)
COUNT_FAIL = re.compile(r"\bFAIL(?:ED)?\b|\bnot ok\b")
EXIT_CODE = re.compile(r"\[Command exited with code (\d+)\]")
# Browser testing repeats calls by nature (the same page reloaded, the same key pressed, the same snapshot): those
# repeats are not going in circles (the 2026-11-14 12:19 consult was such a false alarm).
INTERACTIVE = re.compile(r"(playwright|browser|chrome|puppeteer)__|__(navigate|snapshot|press_key|click|find|"
                         r"screenshot|type|hover|wait|select|scroll)", re.I)

SYSTEM = ("You are a senior software engineer advising a smaller local coding agent that is stuck. You cannot run "
          "anything; you see a brief of its task, the failing output, its code changes and what it already tried. "
          "Find the root cause. Say plainly whether the code or the test is wrong. Give the next concrete steps "
          "(at most 10 short lines), naming exact files, functions and lines, with a small code snippet only where "
          "it is needed. Do not rewrite whole files. If the brief lacks what you need, say which file or output to "
          "look at next.")

NOTE = ("[D.L. CLI] You were stuck ({why}), so D.L. CLI asked a stronger model ({helper}, {model}) for a second "
        "opinion. Its advice:\n\n{advice}\n\nCheck it against the code before you apply it - you know the files, it "
        "only saw a brief. Then continue the task.")


# Patch mode (the user's choice, 2026-11-14): when the stuck work is in known files, DeepSeek writes the fix itself as
# exact old -> new blocks; D.L. CLI checks every OLD block occurs exactly once, and Ray applies and tests them.
PATCH_SYSTEM = ("You fix code for a smaller local coding agent that is stuck. You see its task, why it is stuck, its "
                "changes so far and the full text of the files it works on. You cannot run anything. Find the root "
                "cause and write the fix as patch blocks, nothing else before them:\n"
                "FILE: <the file's path exactly as given in the brief>\n<<<OLD\n<lines copied exactly from the file, "
                "enough of them to be unique>\n===\n<the replacement lines>\nNEW>>>\n"
                "Use as many blocks as needed, smallest change that fixes it, no reformatting. After the blocks, one "
                "line 'CHECK: <how the agent should verify the fix>' and at most 3 short lines on why. If the files "
                "shown are not where the problem is, write no blocks and say which file or output to look at.")

PATCH_NOTE = ("[D.L. CLI] You were stuck ({why}), so D.L. CLI asked a stronger model ({helper}, {model}) to write the "
              "fix. Each OLD block below was checked: it occurs exactly once in its file.\n\n{patch}\n\nApply every "
              "block with replace_file_content (TargetContent = the OLD text, ReplacementContent = the NEW text), "
              "exactly as given, then verify: {check}. If the check fails, say why and fix it yourself.")

PATCH_BLOCK = re.compile(r"FILE:\s*(?P<file>[^\n]+?)\s*\n<<<OLD\n(?P<old>.*?)\n===\n(?P<new>.*?)\n?NEW>>>", re.S)
PATCH_CHECK = re.compile(r"^CHECK:\s*(.+)$", re.M)
SKIP_FILES = re.compile(r"(^|/)(\.env[^/]*|secrets?[^/]*|[^/]*\.(pem|key|p12)|node_modules/.*|\.git/.*|\.jj/.*)$", re.I)
PATCH_FILE_MAX = 200_000


def parse_patch(answer: str, ws: Path) -> tuple[list[dict], list[str], str]:
    """(valid blocks, rejected reasons, check line) from a patch answer.  A block is valid when its file is inside
    the workspace and its OLD text occurs exactly once there (blocks on one file are checked in order)."""
    ws = Path(ws).resolve()
    valid, bad, texts = [], [], {}
    for m in PATCH_BLOCK.finditer(answer or ""):
        raw = m.group("file").strip().strip("`")
        p = (ws / raw).resolve() if not raw.startswith("/") else Path(raw).resolve()
        if p != ws and ws not in p.parents or not p.is_file():
            bad.append(f"{raw}: not a file in the workspace")
            continue
        if p not in texts:
            texts[p] = p.read_text(encoding="utf-8", errors="replace")
        old, new = m.group("old"), m.group("new")
        n = texts[p].count(old) if old else 0
        if n != 1:
            bad.append(f"{raw}: OLD text found {n} times")
            continue
        texts[p] = texts[p].replace(old, new, 1)
        valid.append({"file": str(p), "old": old, "new": new})
    check = PATCH_CHECK.search(answer or "")
    return valid, bad, (check.group(1).strip() if check else "run the project's own check")


PLAN_SYSTEM = ("You review a software plan written by a smaller local coding agent before it is executed. List only "
               "what matters: steps that are missing or in the wrong order, wrong assumptions, risky choices, things "
               "that cannot be verified as planned, and anything far more complex than needed. At most 12 short "
               "bullets, most important first. If the plan is sound, say so in one line. Do not rewrite the plan.")

PLAN_AUDIT_SYSTEM = ("You audit a software plan written by a smaller local coding agent, after a first reviewer. You "
                     "get the user's request, the plan and the first reviewer's notes. Say which of those notes are "
                     "wrong or unimportant, and add what the first review missed: steps that are missing or in the "
                     "wrong order, wrong assumptions, risky choices, things that cannot be verified as planned, and "
                     "anything far more complex than needed. At most 12 short bullets, most important first. If the "
                     "plan and the notes are sound, say so in one line. Do not rewrite the plan.")

PLAN2_NOTE = ("[D.L. CLI] Before the user approves it, two stronger models reviewed your plan: {who1} ({model1}) "
              "first, then {who2} ({model2}) audited the plan and those notes.\n\n## {who1}'s notes\n{first}\n\n"
              "## {who2}'s audit\n{second}\n\nRevise the plan where the notes are right (you know the workspace; "
              "they only saw the plan; where they disagree, the audit saw both), say briefly which notes you did not "
              "take and why, and present the final plan.")

PLAN_NOTE = ("[D.L. CLI] Before the user approves it, a stronger model ({helper}, {model}) reviewed your plan "
             "({why}). Its notes:\n\n{advice}\n\nRevise the plan where the notes are right (you know the workspace; "
             "it only saw the plan), say briefly which notes you did not take and why, and present the final plan.")


# An empty balance or a refused key: no model can answer, so the helper pauses (DL_ADVISOR_PAUSE_S, an hour) instead
# of failing again on every new problem.  Shared by every request of the daemon; a restart clears it.
DEAD_END = re.compile(r"\b40[123]\b|insufficient balance|authentication|invalid api key|api key|unauthori[sz]ed", re.I)
_PAUSE = {"until": 0.0, "why": ""}
# Antigravity or Claude signed out or out of quota: its own pause, the consults go to the next helper meanwhile
AG_DEAD_END = re.compile(r"not signed in|quota|resource.?exhausted|\b429\b|rate.?limit|usage limit", re.I)
_AG_PAUSE = {"until": 0.0, "why": ""}
_PAUSES = {"antigravity": _AG_PAUSE, "claude": {"until": 0.0, "why": ""}}


def paused() -> str | None:
    """Why the helper is paused, or None."""
    return _PAUSE["why"] if time.time() < _PAUSE["until"] else None


def ag_paused() -> str | None:
    return builtin_paused("antigravity")


def builtin_paused(name: str) -> str | None:
    p = _PAUSES.get(name)
    return p["why"] if p and time.time() < p["until"] else None


def helpers() -> list[str]:
    """The order helpers are asked in (DL_ADVISOR_HELPER, e.g. "antigravity,claude,deepseek"); DeepSeek is always last.
    The default, "deepseek", is the helper as it was before Antigravity."""
    raw = re.split(r"[\s,]+", dl_profile.env("DL_ADVISOR_HELPER", "deepseek").strip().lower())
    order = [h for h in dict.fromkeys(raw) if h in BUILTIN_HELPERS]
    return order + ["deepseek"]


def helper() -> str:
    """The helper asked first."""
    return helpers()[0]


def auditor() -> str | None:
    """Plan Mode's second reviewer (DL_ADVISOR_AUDITOR, e.g. "claude"), or None: one review stage, as before."""
    a = dl_profile.env("DL_ADVISOR_AUDITOR", "").strip().lower()
    return a if a in BUILTIN_HELPERS + ("deepseek",) else None


def _available(name: str) -> bool:
    return (paused() if name == "deepseek" else builtin_paused(name)) is None


FINAL_SYSTEM = ("You are the final reviewer of work a smaller local coding agent says it has finished. You get the "
                "approved plan, the agent's final report, and the full text of every file it changed. You cannot run "
                "anything, so reason from the code. Look for: wrong behaviour and bugs (logic, coordinates, off-by-one, "
                "state that is never reset, input handling), crashes, and requirements of the plan that are not met or "
                "only claimed. Ignore style and taste. A changed file that the plan does not mention may be the user's "
                "own work: never ask for a file to be deleted, removed or reverted; at most note it under Optional.\n"
                "Answer in exactly this form. First line: 'VERDICT: PASS' when there is no bug and no unmet plan "
                "requirement, or 'VERDICT: FIX' otherwise. Then under 'Must fix:' one bullet per bug or unmet "
                "requirement, each naming the file, the function or line, what is wrong and how to see it, most "
                "important first (at most 10). Then, optionally, under 'Optional:' at most 5 bullets of minor "
                "suggestions; those never block.")

FINAL_NOTE = ("[D.L. CLI] A final review by a stronger model ({helper}, {model}, round {round} of at most {max}) read "
              "the plan, your report and the changed files, and found problems to fix before this is done:\n\n"
              "{advice}\n\nCheck each point against the code (it could not run anything), fix the real ones, test "
              "them, and say briefly which points you rejected and why. Then report again; the review runs again.")


def enabled() -> bool:
    return dl_profile.env("DL_ADVISOR", "0") == "1" and any(_available(h) for h in helpers())


# ------------------------------------------------------------------ health (2026-12-06)
# The daemon runs the deepseek server's `--check` (key set, GET /user/balance answers) at start and every few hours, so
# a broken helper is known before Ray needs it: each session gets one warn notice per failure, and /status shows it.
HEALTH: dict = {}                       # ok, line, time, since (when the failure began); empty: never checked
_HEALTH_WARNED: dict = {}               # session name -> the failure (its `since`) already told there


def health_check(cfg: dict | None, timeout: float = 60) -> dict:
    """Run the server's --check as McpServer.start runs the server: the entry's command and args, the variables its
    env_inherit names, plus its env (the key from secrets.env).  Records the result in HEALTH and returns it."""
    if not cfg or not cfg.get("command"):
        ok, line = False, "no deepseek server in the MCP catalogue"
    else:
        inherit = cfg.get("env_inherit")
        env = dict(os.environ) if inherit is None else {k: os.environ[k] for k in inherit if k in os.environ}
        env.update({str(k): str(v) for k, v in (cfg.get("env") or {}).items()})
        command = str(cfg["command"])
        exe = shutil.which(command, path=env.get("PATH")) or command
        try:
            r = subprocess.run([exe, *[str(a) for a in cfg.get("args") or []], "--check"], env=env, timeout=timeout,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True)
            out = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
            err = [ln.strip() for ln in (r.stderr or "").splitlines() if ln.strip()]
            ok = r.returncode == 0
            line = (out[-1] if out else "") if ok else ((out or err or [f"exit code {r.returncode}"])[-1])
            line = line.removeprefix("DeepSeek: ")
        except (OSError, subprocess.SubprocessError) as e:
            ok, line = False, f"the check did not run: {e}"
    now = time.time()
    since = HEALTH.get("since") if HEALTH and not HEALTH.get("ok") and not ok else now
    HEALTH.clear()
    HEALTH.update(ok=ok, line=line[:300], time=now, since=since)
    return dict(HEALTH)


def recheck_after(ok: bool, fails: int) -> int:
    """Seconds until the next --check: 6 h while it passes; after `fails` failures in a row 1, 2, 4, 8, 16 min, then
    every 30 min, so a failure at boot (the network not up yet, 2026-12-06) clears within a minute or two."""
    return 6 * 3600 if ok else min(1800, 60 * 2 ** max(0, fails - 1))


def health_notice(session: str) -> str | None:
    """The warn notice a session gets for a failed check, once per failure."""
    if not HEALTH or HEALTH.get("ok") or dl_profile.env("DL_ADVISOR", "0") != "1":
        return None
    if _HEALTH_WARNED.get(session) == HEALTH["since"]:
        return None
    _HEALTH_WARNED[session] = HEALTH["since"]
    return (f"DeepSeek helper unavailable since {time.strftime('%H:%M', time.localtime(HEALTH['since']))}: "
            f"{HEALTH['line']}. " + (f"{WHO[helper()]} is still asked first." if helper() != "deepseek"
                                    else "Ray goes on without it."))


def status_line() -> str:
    """/status: off, paused, ready or unavailable."""
    if dl_profile.env("DL_ADVISOR", "0") != "1":
        return "off (DL_ADVISOR=0)"
    order = helpers()
    if order != ["deepseek"]:
        parts = []
        for i, h in enumerate(order[:-1]):
            why = builtin_paused(h)
            parts.append(f"{WHO[h]} paused until {time.strftime('%H:%M', time.localtime(_PAUSES[h]['until']))}: "
                         f"{why[:120]}" if why else f"{WHO[h]} {'first' if i == 0 else 'next'}")
        audit = f"; Plan Mode audit: {WHO[auditor()]}" if auditor() else ""
        return f"{'; '.join(parts)}; DeepSeek fallback: {_deepseek_status()}{audit}"
    return _deepseek_status()


def _deepseek_status() -> str:
    why = paused()
    if why:
        return f"paused until {time.strftime('%H:%M', time.localtime(_PAUSE['until']))}: {why[:160]}"
    if not HEALTH:
        return "on (not checked yet)"
    at = time.strftime("%H:%M", time.localtime(HEALTH["time"]))
    if HEALTH.get("ok"):
        return f"{HEALTH['line']} (checked {at})"
    return (f"unavailable since {time.strftime('%H:%M', time.localtime(HEALTH['since']))}: {HEALTH['line']} "
            f"(checked {at})")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def failure_signature(text: str) -> str | None:
    """The first failure line of a tool result, with numbers and paths blurred, so the same failure on the next run
    matches; None when the result shows no failure."""
    m = FAIL_LINE.search(text or "")
    code = EXIT_CODE.search(text or "")
    if not m and not (code and code.group(1) != "0"):
        return None
    if m:
        line = m.group(0)
    else:   # no FAIL/Error line: the last line of output before the exit code tells failures apart
        body = (text or "")[:code.start()].strip().splitlines()
        tail = next((l for l in reversed(body) if l.strip() and l.strip() != "Stderr:"), "")
        line = f"exit code {code.group(1)}: {tail.strip()}"
    line = line.strip()
    line = re.sub(r"0x[0-9a-f]+|\d+", "#", line)
    line = re.sub(r"(/[\w.-]+)+", "<path>", line)
    return line[:160]


class Advisor:
    """One request's struggle state and the consults it made."""

    def __init__(self, session_context: dict | None = None):
        self.ctx = session_context or {}
        self.round = 0
        self.last_progress = 0
        self.best_fails: int | None = None
        self.fail_rounds: list[int] = []
        self.sigs: dict[str, int] = {}
        self.raises: list[str] = []
        self.raise_rounds: list[int] = []       # the round of each raise: going in circles means two close together
        self.consults: list[dict] = []
        self.asked: set[str] = set()
        self.tried: list[str] = []
        self.last_fail_text = ""
        self.pro_used = 0
        self.fails_since_consult = 0
        self.touched: dict[str, int] = {}       # workspace file -> times Ray viewed, edited or named it in a command

    # ------------------------------------------------------------------ signals
    def note_raise(self, reason: str | None, tool: str = "") -> None:
        if not reason:
            return
        if reason == "repeated tool call" and INTERACTIVE.search(tool or ""):
            return
        if reason == "tool call sent as text":      # a format slip D.L. CLI already handles (and revives the server);
            return                                  # it is not going in circles (2026-11-14 16:04 false alarm)
        self.raises.append(reason)
        self.raise_rounds.append(self.round)

    def note_result(self, name: str, args: dict, result: str) -> None:
        """One tool result: what was tried, whether it failed, and whether it was progress."""
        arg = ""
        if isinstance(args, dict):
            arg = str(args.get("CommandLine") or args.get("command") or args.get("TargetFile") or args.get("path")
                      or args.get("AbsolutePath") or args.get("query") or "")
        head = (result or "").strip().splitlines()[0][:90] if (result or "").strip() else ""
        self.tried.append(f"{name} {arg[:120]!s} -> {head}")
        self._touch(name, args)
        self.tried = self.tried[-12:]
        sig = failure_signature(result)
        n_fail = len(COUNT_FAIL.findall(result or ""))
        ran_check = bool(EXIT_CODE.search(result or "")) or n_fail or "PASS" in (result or "")
        if sig:
            self.fails_since_consult += 1
            self.sigs[sig] = self.sigs.get(sig, 0) + 1
            self.fail_rounds.append(self.round)
            self.last_fail_text = result or ""
        if ran_check and (n_fail == 0 and not sig or self.best_fails is not None and n_fail < self.best_fails):
            self.last_progress = self.round                     # fewer failures than before, or none
            self.sigs = {sig: 1} if sig else {}                 # the failures left are counted afresh
        if ran_check and (self.best_fails is None or n_fail < self.best_fails):
            self.best_fails = n_fail

    def _touch(self, name: str, args) -> None:
        ws = self.ctx.get("workspace")
        if not ws or not isinstance(args, dict):
            return
        ws = Path(ws).resolve()
        if name in ("view_file", "replace_file_content", "write_to_file"):
            names = [str(args.get("AbsolutePath") or args.get("TargetFile") or args.get("path") or "")]
        elif name == "run_command":
            names = re.findall(r"[\w./-]+\.[A-Za-z]\w{0,5}\b", str(args.get("CommandLine") or args.get("command") or ""))
        else:
            return
        for raw in names:
            if not raw:
                continue
            p = (ws / raw).resolve() if not raw.startswith("/") else Path(raw).resolve()
            if (p.parent == ws or ws in p.parents) and p.is_file() and not SKIP_FILES.search(str(p.relative_to(ws))):
                rel = str(p.relative_to(ws))
                self.touched[rel] = self.touched.get(rel, 0) + 1

    def target_files(self, changed: list[str] | None = None, limit: int = 3) -> dict[str, str]:
        """The workspace files the stuck work is in: those changed in this request first, then the ones Ray touched
        most; text files only, at most PATCH_FILE_MAX characters each."""
        ws = Path(self.ctx.get("workspace") or ".").resolve()
        order = [c for c in (changed or []) if not SKIP_FILES.search(c)]
        order += [k for k, _ in sorted(self.touched.items(), key=lambda kv: -kv[1]) if k not in order]
        out: dict[str, str] = {}
        for rel in order:
            p = (ws / rel).resolve()
            try:
                if not p.is_file() or p.stat().st_size > PATCH_FILE_MAX:
                    continue
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            out[rel] = text
            if len(out) >= limit:
                break
        return out

    def end_round(self) -> None:
        self.round += 1

    # ------------------------------------------------------------------ decision
    def stuck(self) -> tuple[str, str, str] | None:
        """(why, problem key, model) when the helper should ask now, else None."""
        if not enabled() or len(self.consults) >= _int("DL_ADVISOR_MAX", 3):
            return None
        effort = self.ctx.get("effort")
        if self.ctx.get("effort_auto") and effort != "high" and not self.ctx.get("raised"):
            return None                                         # the cheaper rung (thinking on high) comes first
        last = self.consults[-1] if self.consults else None
        since = self.round - last["round"] if last else 10 ** 6
        # Flash's advice did not help: still no progress and more failures since -> Pro, once
        if (last and last.get("model_wanted") != PRO and self.pro_used < _int("DL_ADVISOR_PRO_MAX", 1)
                and self.last_progress <= last["round"] and self.fails_since_consult >= 2
                and since >= _int("DL_ADVISOR_PRO_AFTER", 6)):
            return (f"still stuck {since} rounds after Flash's advice ({self.fails_since_consult} more failed results; "
                    f"first: {last['why'][:120]})"), last["key"] + "#pro", PRO
        if since < _int("DL_ADVISOR_COOLDOWN", 10):
            return None
        repeats = _int("DL_ADVISOR_REPEATS", 3)
        for sig, n in sorted(self.sigs.items(), key=lambda kv: -kv[1]):
            if n >= repeats and sig not in self.asked:
                return f"the same failure came back {n} times: {sig}", sig, FLASH
        stall = _int("DL_ADVISOR_STALL", 12)
        recent_fails = [r for r in self.fail_rounds if r >= self.round - stall]
        if self.round - self.last_progress >= stall and len(recent_fails) >= 3 and "stall" not in self.asked:
            return (f"{self.round - self.last_progress} rounds without progress, {len(recent_fails)} failed results",
                    "stall", FLASH)
        # two repeats close together, not two anywhere in a long request (2026-11-15 09:27: repeats 73 rounds apart
        # in a run that was editing fine got a 7-block patch nobody needed)
        window = _int("DL_ADVISOR_LOOP_WINDOW", 12)
        loops = [r for r, n in zip(self.raises, self.raise_rounds)
                 if r in ("thinking loop", "repeated tool call") and n >= self.round - window]
        failing_lately = any(r >= self.round - 10 for r in self.fail_rounds)
        # two thinking loops are enough on their own (2026-12-06 19:35: three loop-guard stops on a test that never
        # ran, so nothing had failed, and the helper was never asked); repeated calls still need a failure
        thinking = loops.count("thinking loop") >= 2
        if len(loops) >= 2 and (failing_lately or thinking) and "loops" not in self.asked:
            return f"it went in circles ({', '.join(loops[-2:])})", "loops", FLASH
        return None

    # ------------------------------------------------------------------ the brief
    def brief(self, why: str, diff: str = "") -> str:
        task = str(self.ctx.get("user_text") or "").strip()
        plan = self.ctx.get("plan_file")
        parts = [f"## Task\n{task[:3000]}"]
        if plan:
            try:
                text = Path(plan).read_text(encoding="utf-8", errors="replace")
                open_steps = [l for l in text.splitlines() if l.strip().startswith("- [ ]")][:12]
                if open_steps:
                    parts.append("## Open plan steps\n" + "\n".join(open_steps))
            except OSError:
                pass
        parts.append(f"## Why the agent is stuck\n{why}")
        if self.last_fail_text:
            parts.append("## Latest failing output\n" + self.last_fail_text[-6000:])
        if diff:
            parts.append("## Code changes in this request (diff)\n" + diff[:9000])
        if self.tried:
            parts.append("## What it tried (latest last)\n" + "\n".join(f"- {t}" for t in self.tried))
        if self.consults:                      # DeepSeek keeps no session: an earlier answer is sent along again
            last = self.consults[-1]
            parts.append(f"## Advice already given ({last.get('model', '?')}, round {last['round']}); it did not "
                         "lead to progress, so look for another cause\n" + str(last.get("advice", ""))[:3000])
        text = "\n\n".join(parts)
        return text[:BRIEF_MAX]

    # ------------------------------------------------------------------ asking
    def consult(self, registry, why: str, key: str, model: str = FLASH, diff: str = "", approve=None,
                emit=None, *, prompt: str | None = None, system: str | None = None, note: str | None = None,
                max_tokens: int | None = None, order: list[str] | None = None) -> str | None:
        """Ask the helpers in order (`order`, default helpers()) through the registry, each failure handing over to the
        next; the note for the model's messages, or None when nothing came back."""
        self.asked.add(key)
        entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "round": self.round, "why": why, "key": key,
                 "model_wanted": model, "workspace": str(self.ctx.get("workspace") or "")}
        # a helper that cannot be reached is said out loud (2026-12-06: the server did not start for a day and only
        # this log knew)
        def unavailable(reason: str) -> None:
            entry["result"] = reason[:200]
            self._log(entry)
            if emit:
                emit({"type": "notice", "level": "warn",
                      "text": f"DeepSeek helper unavailable: {reason[:200]}. Ray goes on without it."})

        order = [h for h in (order if order is not None else helpers()) if h in WHO]
        text_prompt = prompt if prompt is not None else self.brief(why, diff)
        failed: list[str] = []
        for i, name in enumerate(order):
            if name == "deepseek" or not _available(name):
                continue
            got = self._ask_builtin(name, registry, why, model, entry, approve, emit, text_prompt, system or SYSTEM)
            if got[0] == "ok":
                return self._advice(got[1], why, entry, system, note, WHO[name], emit)
            if got[0] == "stop":                    # refused card or a credential in the brief: no one else is asked
                return None
            failed.append(f"{name}: {got[1][:160]}")
            entry["fallback_from"] = "; ".join(failed)
            nxt = next((h for h in order[i + 1:] if _available(h)), None)
            if nxt is None:
                why_ds = f", and DeepSeek is paused ({paused()[:80]})" if "deepseek" in order and paused() else ""
                unavailable(f"{WHO[name]} failed ({got[1][:120]}){why_ds}")
                return None
            if emit:
                emit({"type": "notice", "level": "warn", "text": f"{WHO[name]} helper failed: "
                      f"{got[1][:160].rstrip('.')}. Asking {WHO[nxt]} instead."})
        if "deepseek" not in order:
            if not failed:
                unavailable("no helper of " + ", ".join(order) + " can be asked now")
            return None
        if registry is None or not getattr(registry, "active", False) or "deepseek" not in registry.catalog:
            unavailable("no deepseek server in the MCP catalogue")
            return None
        if not registry.owns(TOOL):
            out = registry.enable("deepseek", "the DeepSeek helper")
            if out.startswith("error") or not registry.owns(TOOL):
                unavailable(out)
                return None
        args = {"prompt": text_prompt, "system": system or SYSTEM,
                "include_thinking": False, "model": model,
                "web": dl_profile.env("DL_ADVISOR_WEB", "0") == "1",
                # Pro thinks long and its thinking counts against max_tokens: 8192 left it 164 characters of answer
                "max_tokens": max_tokens or (32768 if model == PRO else 16384)}
        blocked = registry.leak(args)
        if blocked:
            entry["result"] = "blocked: the brief held a credential"
            self._log(entry)
            return None
        ask = registry.approval(TOOL, args)
        if ask and not self.ctx.get("yolo") and approve is not None:
            if not approve("tool", ask[0], "D.L. CLI's DeepSeek helper: " + ask[1]):
                entry["result"] = "denied by the user"
                self._log(entry)
                return None
        if emit:
            emit({"type": "notice", "level": "info",
                  "text": f"Asking DeepSeek for help: {why[:160]} (DL_ADVISOR=0 turns this off)."})
        t0 = time.time()
        text = registry.call(TOOL, args, cancel=self.ctx.get("cancel"))
        entry.update(seconds=round(time.time() - t0, 1), sent_chars=len(args["prompt"]), got_chars=len(text or ""))
        # a failed call starts with the registry's "error: " or the server's own error line; advice that merely
        # begins with the word "Error..." is advice
        if not text or text.lstrip().startswith(("error: ", "error:", "Error: DEEPSEEK_API_KEY", "DeepSeek API Error")):
            entry["result"] = (text or "empty")[:200]
            msg = f"DeepSeek helper failed: {(text or 'empty')[:160]}"
            if DEAD_END.search(text or ""):
                hold = _int("DL_ADVISOR_PAUSE_S", 3600)
                _PAUSE.update(until=time.time() + hold, why=(text or "")[:160])
                entry["paused_s"] = hold
                msg += (f" The helper is paused for {hold // 60} min (no model can answer: balance or key); Ray goes on "
                        "alone. After topping up, restart dl-ai-sessiond to resume at once.")
            self._log(entry)
            if emit:
                emit({"type": "notice", "level": "warn", "text": msg})
            return None
        return self._advice(text, why, entry, system, note, "DeepSeek", emit)

    def _advice(self, text: str, why: str, entry: dict, system: str | None, note: str | None, who: str,
                emit=None) -> str:
        """A helper's answer: logged, kept for the next brief, and turned into the note for the model."""
        m = re.search(r"\[model: ([^\];]+)", text)
        model = m.group(1).strip() if m else "auto"
        advice = re.sub(r"^\s*\[model: [^\]]*\]\s*|\n*\[model: [^\]]*\]\s*$", "", text).strip()
        entry.update(result="ok", model=model, fails_before=self.best_fails)
        if who != "DeepSeek":
            entry["helper"] = who.lower()
        self.consults.append({**entry, "advice": advice[:3000], "who": who})  # kept for the next brief, not logged
        self.fails_since_consult = 0
        if model == PRO or entry["model_wanted"] == PRO:
            self.pro_used += 1
        self._log(entry)
        if emit and system != PATCH_SYSTEM:                    # patch() reports what it hands over itself
            emit({"type": "notice", "level": "info", "text": f"{who} ({model}) answered in {entry['seconds']} s; "
                                                             "its advice was handed to Ray."})
        # a patch is parsed by patch(): it gets the whole answer (cut at 8,000 it lost its later blocks)
        return (note or NOTE).format(why=why[:200], model=model, helper=who,
                                     advice=advice if system == PATCH_SYSTEM else advice[:8000])

    def _ask_builtin(self, name: str, registry, why: str, model: str, entry: dict, approve, emit, prompt: str,
                     system: str) -> tuple[str, str]:
        """Ask the antigravity or claude built-in: ("ok", answer), ("stop", why: a refused card or a credential,
        nothing more is asked) or ("failed", why: the consult goes to the next helper)."""
        who = WHO[name]
        tool = f"{name}__ask_hard" if model == PRO else f"{name}__ask_easy"
        if registry is None or not getattr(registry, "active", False) or name not in registry.catalog:
            return "failed", f"no {name} entry in the MCP catalogue"
        if not registry.owns(tool):
            out = registry.enable(name, f"the {who} helper")
            if out.startswith("error") or not registry.owns(tool):
                return "failed", out
        args = {"prompt": prompt, "instructions": system}
        if registry.leak(args):
            entry["result"] = "blocked: the brief held a credential"
            self._log(entry)
            return "stop", "credential"
        ask = registry.approval(tool, args)
        if ask and not self.ctx.get("yolo") and approve is not None:
            if not approve("tool", ask[0], f"D.L. CLI's {who} helper: " + ask[1]):
                entry.update(result="denied by the user", helper=name)
                self._log(entry)
                return "stop", "denied"
        if emit:
            emit({"type": "notice", "level": "info",
                  "text": f"Asking {who} for help: {why[:160]} (DL_ADVISOR=0 turns this off)."})
        t0 = time.time()
        text = registry.call(tool, args, cancel=self.ctx.get("cancel"))
        entry.update(seconds=round(time.time() - t0, 1), sent_chars=len(prompt), got_chars=len(text or ""))
        if not text or text.lstrip().lower().startswith("error:"):
            reason = (text or "empty").strip()
            if reason.lower().startswith("error: error:"):
                reason = reason[7:]
            if AG_DEAD_END.search(reason):
                hold = _int("DL_ADVISOR_PAUSE_S", 3600)
                _PAUSES[name].update(until=time.time() + hold, why=reason[:160])
                entry[f"{name}_paused_s"] = hold
            if self.ctx.get("cancel") is not None and self.ctx["cancel"].is_set():
                entry.update(result="stopped by the user", helper=name)
                self._log(entry)
                return "stop", "stopped"
            return "failed", reason
        return "ok", text

    def patch(self, registry, why: str, key: str, model: str = FLASH, files: dict[str, str] | None = None,
              diff: str = "", approve=None, emit=None) -> str | None:
        """Patch mode: DeepSeek writes the fix for the files the stuck work is in.  The note hands Ray the blocks whose
        OLD text matches its file exactly once; with none valid, the answer goes to Ray as advice."""
        files = files or {}
        if not files:
            return self.consult(registry, why, key, model, diff=diff, approve=approve, emit=emit)
        body = [self.brief(why, diff)]
        budget = 60000 - len(body[0])
        for rel, text in files.items():
            chunk = f"## File {rel}\n```\n{text}\n```"
            if len(chunk) > budget:
                continue                        # a cut file cannot be patched exactly; leave it out
            body.append(chunk)
            budget -= len(chunk)
        if len(body) == 1:                      # no full file fit in the brief budget: ask for advice instead
            return self.consult(registry, why, key, model, diff=diff, approve=approve, emit=emit)
        answer = self.consult(registry, why, key, model, approve=approve, emit=emit, prompt="\n\n".join(body),
                              system=PATCH_SYSTEM, note="{advice}")
        if answer is None:
            return None
        got = self.consults[-1].get("model", model) if self.consults else model
        who = self.consults[-1].get("who", "DeepSeek") if self.consults else "DeepSeek"
        valid, bad, check = parse_patch(answer, Path(self.ctx.get("workspace") or "."))
        if self.consults:
            self.consults[-1].update(patch_blocks=len(valid), patch_rejected=len(bad))
        if not valid:
            if emit:
                emit({"type": "notice", "level": "warn", "text": f"{who} ({got})'s patch did not match the files ("
                      + "; ".join(bad[:3] or ["no blocks"]) + "); handed to Ray as advice."})
            return NOTE.format(why=why[:200], model=got, helper=who, advice=answer[:8000])
        ws = Path(self.ctx.get("workspace") or ".").resolve()
        shown = []
        for b in valid:
            rel = str(Path(b["file"]).relative_to(ws)) if ws in Path(b["file"]).parents else b["file"]
            shown.append(f"FILE: {rel}\n<<<OLD\n{b['old']}\n===\n{b['new']}\nNEW>>>")
        if bad:
            shown.append("(Dropped, they did not match the file: " + "; ".join(bad[:5]) + ".)")
        if emit:
            emit({"type": "notice", "level": "info", "text": f"{who} ({got}) wrote a patch in "
                  f"{self.consults[-1].get('seconds', '?') if self.consults else '?'} s: {len(valid)} block(s)"
                  + (f", {len(bad)} dropped" if bad else "") + "; handed to Ray to apply and test."})
        return PATCH_NOTE.format(why=why[:200], model=got, helper=who, patch="\n\n".join(shown)[:16000],
                                 check=check[:300])

    def review_plan(self, registry, plan: str, approve=None, emit=None) -> str | None:
        """Plan Mode: Pro reads Ray's finished plan once and lists gaps and risks; the note asks Ray to revise it before
        the Execute card.  None when it is off, refused, or nothing came back."""
        if not enabled() or dl_profile.env("DL_ADVISOR_PLAN_REVIEW", "1") == "0" or not (plan or "").strip():
            return None
        task = str(self.ctx.get("user_text") or "").strip()
        prompt = (f"## The user's request\n{task[:4000]}\n\n## The agent's plan\n{plan[:16000]}")
        if not auditor():
            return self.consult(registry, "plan review", "plan", model=PRO, approve=approve, emit=emit,
                                prompt=prompt, system=PLAN_SYSTEM, note=PLAN_NOTE)
        first = self.consult(registry, "plan review", "plan", model=PRO, approve=approve, emit=emit,
                             prompt=prompt, system=PLAN_SYSTEM, note="{advice}")
        if first is None:
            return None
        c1 = self.consults[-1]
        chain = self._audit_chain(c1["who"])
        second = self.consult(registry, "plan audit", "plan#audit", model=PRO, approve=approve, emit=emit,
                              prompt=f"{prompt}\n\n## The first reviewer's notes ({c1['who']}, {c1['model']})\n"
                                     f"{first[:8000]}", system=PLAN_AUDIT_SYSTEM, note="{advice}", order=chain) \
            if chain else None
        if second is None:                     # the audit could not be asked: the first review alone
            return PLAN_NOTE.format(why="plan review", model=c1["model"], helper=c1["who"], advice=first[:8000])
        c2 = self.consults[-1]
        return PLAN2_NOTE.format(who1=c1["who"], model1=c1["model"], who2=c2["who"], model2=c2["model"],
                                 first=first[:8000], second=second[:8000])

    @staticmethod
    def _audit_chain(first_who: str) -> list[str]:
        """Who audits after `first_who` answered the first stage: the auditor, then DeepSeek, never the same one."""
        a = auditor()
        return [h for h in dict.fromkeys([a, "deepseek"]) if h and WHO[h] != first_who]

    def final_label(self) -> str:
        """Who the next final review round asks, for the daemon's notice."""
        a = auditor()
        if getattr(self, "final_stage", 1) == 2:
            return HARD_NAME.get(a or "deepseek", "DeepSeek Pro")
        first = HARD_NAME[helper()]
        return f"{first}, then {HARD_NAME[a]} once it passes" if a and a != helper() else first

    def final_review(self, registry, plan: str, report: str, files: dict[str, str], round_no: int,
                     approve=None, emit=None) -> tuple[str, str | None]:
        """A plan run that the agent says is done: Pro reviews the plan, the final report and the changed files.
        ('pass', None), ('fix', note to send the agent back with), or ('skip', None) when it could not ask."""
        if not enabled() or dl_profile.env("DL_ADVISOR_FINAL", "1") == "0":
            return "skip", None
        rounds = _int("DL_ADVISOR_FINAL_MAX", 5)
        body = [f"## The user's request\n{str(self.ctx.get('user_text') or '')[:3000]}",
                f"## The approved plan\n{plan[:12000]}", f"## The agent's final report\n{report[:5000]}"]
        budget = 60000 - sum(map(len, body))
        for name, text in files.items():
            chunk = f"## File {name}\n```\n{text}\n```"
            if len(chunk) > budget:
                chunk = chunk[:max(0, budget - 60)] + "\n[... file cut: the brief is full]\n```"
            body.append(chunk)
            budget -= len(chunk)
            if budget <= 0:
                break
        prompt = "\n\n".join(body)
        template = FINAL_NOTE.replace("{round}", str(round_no)).replace("{max}", str(rounds))
        passed_first = False
        if getattr(self, "final_stage", 1) == 1:
            note = self.consult(registry, f"final review round {round_no}", f"final#{round_no}", model=PRO,
                                approve=approve, emit=emit, prompt=prompt, system=FINAL_SYSTEM, note=template)
            if note is None:
                return "skip", None
            verdict = re.search(r"VERDICT:\s*(PASS|FIX)", note)
            if not (verdict and verdict.group(1) == "PASS"):
                return "fix", note
            chain = self._audit_chain(self.consults[-1]["who"]) if auditor() else []
            if not chain:
                return "pass", None
            # the first reviewer passed it: from now on the auditor reviews (Plan Mode's second stage)
            self.final_stage, self.final_chain, passed_first = 2, chain, True
            if emit:
                emit({"type": "notice", "level": "info", "text": f"Final review: {self.consults[-1]['who']} passed "
                      f"it in round {round_no}; {WHO[chain[0]]} audits it now."})
        note = self.consult(registry, f"final audit round {round_no}", f"final#{round_no}#audit", model=PRO,
                            approve=approve, emit=emit, prompt=prompt, system=FINAL_SYSTEM, note=template,
                            order=getattr(self, "final_chain", None) or self._audit_chain(""))
        if note is None:
            return ("pass" if passed_first else "skip"), None
        verdict = re.search(r"VERDICT:\s*(PASS|FIX)", note)
        if verdict and verdict.group(1) == "PASS":
            return "pass", None
        return "fix", note

    def finish(self) -> None:
        """At the end of the request: log whether each consult was followed by progress."""
        for c in self.consults:
            self._log({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "outcome_of": c["time"],
                       "progress_after": self.last_progress > c["round"], "fails_now": self.best_fails,
                       "rounds_after": self.round - c["round"]})

    @staticmethod
    def _log(entry: dict) -> None:
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass
