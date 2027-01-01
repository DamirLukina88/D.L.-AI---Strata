#!/usr/bin/env python3
"""dl_sessiond.py - D.L. AI shared CLI sessions: one agent session, driven from any number of clients at once.

The agent (dl_cli's loop, tools and prompts) runs here, not in a terminal.  Clients attach over a Unix socket and
all see the same live event stream: the terminal (`dl_cli.py --attach`) and the web app's Code tab (bridged by
serve/server.py at /api/code/session).  Start a task on the phone, continue it in Konsole, and back.

Protocol: JSON lines on $XDG_RUNTIME_DIR/dl-ai/sessiond.sock (mode 600).
  {"op": "attach", "session": "dl-ai-code"}       -> {"type": "hello", "state": {...}, "events": [...]}, then live
  {"op": "input", "session": ..., "text": "...", "effort": "none"}  a prompt, a /command or !shell; effort (optional):
                                                  this turn's thinking level, over the session's /effort; voice: true adds the spoken-answer note
  {"op": "approve" | "deny", "session": ..., "id": "..."}
  {"op": "interrupt", "session": ...}
  {"op": "export", "session": ...}                -> {"type": "export", "markdown": ..., "filename": ...}
  {"op": "archives", "session": ..., "query": ""} -> {"type": "archives", "items": [...]}: saved conversations
  {"op": "archive_rename", "session": ..., "id": ..., "title": ...} / {"op": "archive_delete", ..., "id": ...}
  (/clear, /new, /sessions, /resume N, /rename, /delete are the same as input; resume is input "/resume <id>")
An attached connection may send further ops; any other connection gets one {"type": "ok"} (or an error) reply.

Sessions persist in ~/.local/state/dl-ai/sessions/<name>.json (history, workspace, mode, recent events).
"""
from __future__ import annotations

import datetime
import json
import os
import queue
import re
import signal
import socket
import socketserver
import sys
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dl_cli as cli  # noqa: E402
import dl_effort  # noqa: E402
import dl_mcp  # noqa: E402
import dl_prompt  # noqa: E402
import dl_schedule  # noqa: E402
from dl_auditing import format_health_card, get_system_health  # noqa: E402

RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "dl-ai"
SOCKET_PATH = RUNTIME / "sessiond.sock"
STATE_DIR = Path.home() / ".local" / "state" / "dl-ai" / "sessions"
DEFAULT_SESSION = "dl-ai-code"
REPLAY_MAX = 3000                 # events kept for a client that attaches later
# Every event, one JSON line each, in <name>/<date>.jsonl (off with DL_TRANSCRIPT=0). The replay above keeps only
# the last 3,000 and the chat export only what is still in the context: on 2026-10-20 the CONTRA export had 47 of
# its 4,383 messages.  "/save full" renders the transcript since the last /clear.
TRANSCRIPT_DIR = STATE_DIR.parent / "transcripts"
APPROVAL_TIMEOUT = 30 * 60        # an unanswered approval is a "no"
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
NAME_OK = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

EFFORTS = ("none", "low", "medium", "high")
SESSION_EFFORTS = EFFORTS + ("auto",)
EXECUTE_PLAN = ("Proceed with executing the plan now. Perform the necessary tool calls (edits, writes, tests, "
                "commands) to implement the agreed plan.")
EXECUTE_PLAN_FILE = ("Execute the approved plan in {plan} now, step by step, with the tool calls it needs (edits, "
                     "writes, tests, commands). Keep its \"## Progress\" checklist current: tick each line (\"- [x]\") "
                     "as soon as its own check passes - one line at a time, not when the whole section is done - "
                     "and if you cannot go on, add a \"Blocked: <reason>\" line and say why. "
                     "The task is done when every step is ticked.")


def plain(text: str) -> str:
    return ANSI.sub("", text or "")


def asks_user(reply: str) -> bool:
    """Ray's reply ends with a question to the user: a "?" with only closing quotes, brackets, markdown, spaces or an
    emoji such as 🐾 after it.  A reply that ends in a code block does not count (a "?" there is code)."""
    tail = (reply or "").rstrip()
    if tail.endswith("```"):
        return False
    i = tail.rfind("?")
    return i >= 0 and not re.search(r"[^\W_]|[.!:;]", tail[i + 1:])


# How an answer to Ray's question starts (short_answer), after fillers such as "um" or "okay": one of these words, one
# of these pairs ("go ahead"), an ordinal ("the second one") or a number.  A few are Croatian.
ANSWER_WORDS = frozenset("yes yeah yep yup yea ya sure correct exactly agreed absolutely definitely no nope nah both "
                         "neither either option da ne nemoj može moze važi vazi naravno hajde ajde".split())
ANSWER_PAIRS = frozenset(tuple(p.split()) for p in (
    "go ahead", "go for", "go on", "go with", "do it", "do that", "do both", "do so", "please do", "let's do",
    "let's go", "sounds good", "not now", "not yet", "of course"))
ANSWER_FILLERS = frozenset("um uh uhm er erm hmm hm oh ah well so then ok okay alright fine dobro pa aha".split())
ORDINALS = frozenset("first second third fourth fifth last other former latter".split())
SHORT_ANSWER_WORDS = 12


def short_answer(prompt: str) -> bool:
    """The prompt reads like an answer to a question of Ray's: at most SHORT_ANSWER_WORDS words that start, after
    fillers such as "um" or "okay", with "yes", "no", "sure", "go ahead", "do it", "the second one", "option 2" or a
    number; fillers alone ("okay") count too.  "hi there", a new request, or a Croatian question ("da li ...", "može li
    ...") do not."""
    words = re.findall(r"[^\W_]+(?:'[^\W_]+)*", (prompt or "").lower().replace("’", "'"))
    if not words or len(words) > SHORT_ANSWER_WORDS:
        return False
    while words and words[0] in ANSWER_FILLERS:
        words.pop(0)
    if not words:
        return True
    first, second = words[0], (words[1] if len(words) > 1 else "")
    if second == "li":                              # "da li", "može li", "je li": a question in Croatian
        return False
    return (first in ANSWER_WORDS or (first, second) in ANSWER_PAIRS
            or re.fullmatch(r"\d+(?:st|nd|rd|th)?", first) is not None
            or (first in ORDINALS and second in ("", "one", "option", "choice", "way"))
            or (first == "the" and second in ORDINALS)
            or (first == "number" and second.isdigit()))


def idle_words(seconds: float) -> str:
    """'14 minutes', '3 hours': how long a session was not used, for the new-conversation notice."""
    if seconds >= 5400:
        n, unit = round(seconds / 3600), "hour"
    elif seconds >= 90:
        n, unit = round(seconds / 60), "minute"
    else:
        n, unit = round(seconds), "second"
    return f"{n} {unit}{'' if n == 1 else 's'}"


_save_lock = threading.Lock()

# ---------------------------------------------------------------- saved sessions
# /clear and /new keep the conversation they end in ARCHIVE_DIR/<session>/<id>.json (messages, replay events, mode,
# workspace); index.json holds each one's title and dates for the list.  /resume brings one back (the conversation it
# replaces is kept the same way first); /delete moves the file to .deleted/, so nothing is lost by a wrong click.
ARCHIVE_DIR = STATE_DIR.parent / "archive"
# A turn that is running has a marker here; a turn cut off by an out-of-memory kill (of the daemon, or of the engine
# after its retries) is resumed once, automatically (the user's choice, 2026-11-14).  A normal stop removes it.
RUN_DIR = STATE_DIR.parent / "running"
RESUME_TEXT = ("[D.L. CLI] The PC ran out of memory (or the engine stopped) and this task was cut off mid-turn. "
               "Resume where you stopped. The handoff brief and PLAN.md are current; check the files on disk before "
               "redoing anything.")
RESUME_MAX_AGE_S = float(os.environ.get("DL_RESUME_MAX_AGE_S") or 7200)
RESUME_DELAY_S = float(os.environ.get("DL_RESUME_DELAY_S") or 20)
# A prompt that comes this long after the last turn ended starts a new conversation, so old turns are not sent again
# with a request that has nothing to do with them (the user's choice, 2026-12-05); the old one is saved as /clear saves
# it.  0 turns it off.  Not while an approved plan has open items, nor, up to NEW_CHAT_ASKED_MAX_S, while "Execute this
# plan?" is open or the prompt is a short answer ("yes", "go ahead") to the question his last reply ended with.  Any
# prompt counted as an answer at first, but his replies often end with a question ("What's on your mind today?"), so
# "hi there" 22 minutes later kept the conversation (the user's report, 2026-12-05).
NEW_CHAT_IDLE_S = float(os.environ.get("DL_NEW_CHAT_IDLE_S") or 600)
NEW_CHAT_ASKED_MAX_S = float(os.environ.get("DL_NEW_CHAT_ASKED_MAX_S") or 3600)
# A reply of at most FOLLOW_WORDS_MAX words, sent within FOLLOW_WORDS_S of the last turn's end, carries on that turn's
# request for the words-rules (live 2026-12-10: "play music", "on YouTube music", then "algorithm" was refused as a
# request of its own).  0 turns it off.
FOLLOW_WORDS_S = float(os.environ.get("DL_FOLLOW_WORDS_S") or 180)
FOLLOW_WORDS_MAX = 3


def brief_follow_up(prompt: str, since_last: float | None) -> bool:
    """`prompt` reads as a few words added to the request just made: FOLLOW_WORDS_MAX words or fewer, no question
    mark, no /command or !shell, sent within FOLLOW_WORDS_S of the last turn's end."""
    text = (prompt or "").strip()
    if FOLLOW_WORDS_S <= 0 or since_last is None or since_last > FOLLOW_WORDS_S:
        return False
    if not text or "?" in text or text.startswith(("/", "!")):
        return False
    return 0 < len(re.findall(r"[^\W_]+", text)) <= FOLLOW_WORDS_MAX
CONTINUE_WORDS = ("/continue", "continue", "keep going", "go on", "proceed")   # carry on the task (cli.CONTINUE_PROMPT)
ARCHIVE_ID = re.compile(r"^[0-9a-f]{8}$")
_archive_lock = threading.RLock()


def _archive_folder(session: str) -> Path:
    return ARCHIVE_DIR / session


def _write_private(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def _archive_meta(data: dict) -> dict:
    return {k: data.get(k) for k in ("id", "title", "created", "updated", "turns", "workspace", "mode")}


def _archive_index(session: str) -> dict[str, dict]:
    """id -> meta; rebuilt from the files when index.json is missing or damaged."""
    folder = _archive_folder(session)
    try:
        idx = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        if isinstance(idx, dict):
            return {k: v for k, v in idx.items() if ARCHIVE_ID.match(k) and isinstance(v, dict)
                    and (folder / f"{k}.json").is_file()}
    except (OSError, ValueError):
        pass
    idx = {}
    for p in folder.glob("*.json") if folder.is_dir() else []:
        if ARCHIVE_ID.match(p.stem):
            try:
                idx[p.stem] = _archive_meta(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    if idx:
        _write_private(folder / "index.json", idx)
    return idx


def archive_list(session: str, query: str = "") -> list[dict]:
    """Saved conversations, newest first, each with its list number `n` (the same with or without a search).
    `query`: the words must all appear in the title or in a user or assistant message; `snippet` shows where."""
    with _archive_lock:
        items = sorted(_archive_index(session).values(), key=lambda m: m.get("updated") or 0, reverse=True)
    for n, m in enumerate(items, 1):
        m["n"] = n
    words = [w for w in query.lower().split() if w]
    if not words:
        return items
    found = []
    for m in items:
        title = (m.get("title") or "").lower()
        if all(w in title for w in words):
            found.append(m)
            continue
        data = archive_read(session, m["id"]) or {}
        texts = [dl_prompt.without_notes(c) for c in (msg.get("content") for msg in data.get("messages") or []
                                                      if isinstance(msg, dict) and msg.get("role") in ("user", "assistant"))
                 if isinstance(c, str)]                     # Ray's notes for the model are not what was said
        blob = "\n".join(texts)
        low = blob.lower()
        if all(w in low or w in title for w in words):
            at = low.find(words[0])
            if at >= 0:
                s = blob[max(0, at - 40):at + 80].replace("\n", " ").strip()
                m["snippet"] = ("…" if at > 40 else "") + s + "…"
            found.append(m)
    return found


def archive_read(session: str, aid: str) -> dict | None:
    if not ARCHIVE_ID.match(aid or ""):
        return None
    try:
        data = json.loads((_archive_folder(session) / f"{aid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def archive_write(session: str, data: dict) -> None:
    with _archive_lock:
        folder = _archive_folder(session)
        _write_private(folder / f"{data['id']}.json", data)
        idx = _archive_index(session)
        idx[data["id"]] = _archive_meta(data)
        _write_private(folder / "index.json", idx)


def archive_resolve(session: str, ref: str) -> str | None:
    """A list number (as /sessions shows it) or an id -> the id."""
    ref = (ref or "").strip().lstrip("#")
    items = archive_list(session)
    if ref.isdigit() and not ARCHIVE_ID.match(ref):
        n = int(ref)
        return items[n - 1]["id"] if 1 <= n <= len(items) else None
    return ref if any(m["id"] == ref for m in items) else None


def archive_rename(session: str, aid: str, title: str) -> bool:
    title = " ".join((title or "").split())[:120]
    with _archive_lock:
        data = archive_read(session, aid)
        if data is None or not title:
            return False
        data["title"] = title
        data["renamed"] = True
        archive_write(session, data)
    return True


def archive_take(session: str, aid: str, deleted: bool) -> bool:
    """Remove a saved conversation from the list: into .deleted/ (`deleted`), or gone because it is live again."""
    with _archive_lock:
        folder = _archive_folder(session)
        src = folder / f"{aid}.json"
        if not ARCHIVE_ID.match(aid or "") or not src.is_file():
            return False
        if deleted:
            (folder / ".deleted").mkdir(exist_ok=True, mode=0o700)
            src.replace(folder / ".deleted" / f"{aid}-{time.strftime('%Y%m%d-%H%M%S')}.json")
        else:
            src.unlink()
        idx = _archive_index(session)
        idx.pop(aid, None)
        _write_private(folder / "index.json", idx)
    return True


def archive_list_text(session: str, query: str = "") -> str:
    items = archive_list(session, query)
    if not items:
        return f"No saved conversation matches {query!r}." if query else \
            "No saved conversations yet: /clear or /new keeps the current one here."
    lines = []
    for m in items:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("updated") or 0))
        lines.append(f"{m['n']:>3}. {m.get('title') or '(untitled)'}  ·  {m.get('turns') or 0} prompts  ·  {when}"
                     f"  ·  {m['id']}" + (f"\n       {m['snippet']}" if m.get("snippet") else ""))
    return "\n".join(lines) + "\n\n/resume N brings one back · /rename N <title> · /delete N"


class Session:
    def __init__(self, name: str, workspace: Path):
        self.name = name
        self.workspace = workspace
        self.mode = "act"
        self.yolo = False
        self.effort: str | None = "auto"          # /effort: this session's thinking level; default auto
        self.devices: dict[str, str] = {}         # origin -> where it types from (phone, pc, remote; the server says)
        self.last_auto: tuple[str, str] | None = None
        self.messages: list[dict] = [{"role": "system", "content": cli.build_dl_system_prompt(workspace, "act")}]
        self.events: list[dict] = []
        self._open_block: dict | None = None    # the thinking/text block still growing; transcribed once complete
        self.seq = 0
        self.clients: set[queue.Queue] = set()
        self.lock = threading.RLock()
        self.busy = False
        self.cancel = threading.Event()
        self.queue: list[dict] = []              # inputs sent while busy; picked up between tool rounds or turns
        self.pending: dict[str, dict] = {}       # approval id -> {"event", "ok", "kind", ...}
        self.plan_offer: str | None = None       # id of an open "Execute this plan?" offer
        self.plan_file: str | None = None        # the approved plan (PLAN.md) the done check holds the agent to
        self.git_ok = False                      # the task in progress was started by a request that asked for git
        self.task_text = ""                      # the words of the task in progress (its request + follow-ups): the
        #                                          words-rules (git, global memory, phone actions) read them
        self._plan_mtime: int | None = None      # the plan's mtime when a state was last sent for it
        self.archive_id: str | None = None       # the saved conversation this one was resumed from (kept under it)
        self.title: str | None = None            # /rename's title; otherwise the first prompt names it
        self.created: float | None = None
        self.last_used: float | None = None      # when the last turn ended (new_chat_due); None: none ended yet
        # MCP servers, on while a request needs them; "code": the mail and drive servers are allowed here, not in the REPL
        self.mcp = dl_mcp.McpRegistry(surface="code", notify=lambda t, level="info": self.notice(f"MCP {t}", level))
        self.mcp.on_change = self.emit_state

    # ---------------------------------------------------------------- events
    def emit(self, ev: dict) -> None:
        with self.lock:
            self.seq += 1
            ev = {**ev, "seq": self.seq, "ts": round(time.time(), 3)}
            if ev["type"] == "progress":                       # "Reading the prompt… 42 s": live only, never replayed
                for q in list(self.clients):                   # or transcribed, and it leaves an open block open
                    q.put(ev)
                return
            open_blk = self._open_block
            merge = bool(open_blk is not None and ev["type"] in ("thinking", "text")
                         and open_blk["type"] == ev["type"])    # never grow a block already transcribed
            if ev["type"] in ("thinking", "text"):             # a stable id for the block, live and in replay
                ev["block"] = open_blk.get("block", open_blk["seq"]) if merge else self.seq
            if merge:
                open_blk["text"] += ev["text"]                 # replay keeps one block, live clients get deltas
                open_blk["seq"] = ev["seq"]
            else:
                if open_blk is not None and ev["type"] != "state":   # the block before this event is complete
                    self._transcribe(open_blk)
                    self._open_block = None
                stored = dict(ev)
                self.events.append(stored)
                if ev["type"] in ("thinking", "text"):
                    self._open_block = stored
                else:
                    self._transcribe(stored)
                if len(self.events) > REPLAY_MAX:
                    del self.events[:len(self.events) - REPLAY_MAX]
            for q in list(self.clients):
                q.put(ev)
        if ev["type"] == "tool_result":
            self._plan_changed()

    def _transcribe(self, ev: dict) -> None:
        if os.environ.get("DL_TRANSCRIPT") != "1":       # main() turns it on; tests that import this stay off
            return
        try:
            folder = TRANSCRIPT_DIR / self.name
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            day = time.strftime("%Y-%m-%d", time.localtime(ev.get("ts") or time.time()))
            fd = os.open(folder / f"{day}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            pass                                 # a full disk must not stop the session

    def _plan_changed(self) -> None:
        """A tool may have ticked the plan: send a fresh state when PLAN.md changed, so the Code tab's plan chip
        follows a long YOLO request instead of showing the count from its start (2026-10-20: 15/99 shown at 27/99)."""
        pf = self.plan_file
        if not pf:
            return
        try:
            mtime = os.stat(pf).st_mtime_ns
        except OSError:
            return
        if mtime != self._plan_mtime:
            self._plan_mtime = mtime
            self.emit_state()

    def memory_label(self) -> str:
        """Where this session's memory lives: '<store> · <project>' for the shared store, else the wiki folder."""
        store = cli.memory_store()
        if store:
            return f"{store} · {cli.dl_memory.resolve_project_slug(self.workspace, store)}"
        return str(cli.resolve_wiki_root(self.workspace) or "")

    def state(self) -> dict:
        handoff_part, _, _, _ = cli._prior_handoff(self.messages)
        return {"type": "state", "session": self.name, "workspace": str(self.workspace), "mode": self.mode,
                "settings": cli.chat_settings_summary(), "effort": self.effort, "yolo": self.yolo, "busy": self.busy,
                "wiki": self.memory_label(),
                "mcp": [m for m in self.mcp.status() if m["on"]], "plan": self.plan_summary(),
                "handoff": handoff_part,
                "title": self.title or self.auto_title(), "saved": len(archive_list(self.name)),
                "queued": [{"id": q["id"], "text": q["text"], "origin": q["origin"], "voice": q["voice"]}
                           for q in self.queue],
                "pending": [{"id": k, "kind": v["kind"], "summary": v["summary"], "reason": v["reason"]}
                            for k, v in self.pending.items()]}

    def plan_summary(self) -> dict | None:
        """For the web Code tab's plan chip: the active plan's file and its Progress counts."""
        if not self.plan_file or not Path(self.plan_file).is_file():
            return None
        _, open_items, done_items, blocked = cli.plan_progress(Path(self.plan_file))
        p = Path(self.plan_file)
        return {"file": str(p.relative_to(self.workspace)) if p.is_relative_to(self.workspace) else str(p),
                "done": len(done_items), "open": len(open_items), "blocked": blocked}

    def emit_state(self) -> None:
        self.emit(self.state())

    def output(self, title: str, text: str, kind: str = "output") -> None:
        self.emit({"type": kind, "title": title, "text": plain(text), "ansi": text})

    def notice(self, text: str, level: str = "info") -> None:
        self.emit({"type": "notice", "level": level, "text": text})

    # ---------------------------------------------------------------- persistence
    def path(self) -> Path:
        return STATE_DIR / f"{self.name}.json"

    def save(self) -> None:
        with self.lock, _save_lock:
            if self._open_block is not None and not self.busy:   # between turns the last block cannot grow
                self._transcribe(self._open_block)
                self._open_block = None
            data = {"name": self.name, "workspace": str(self.workspace), "mode": self.mode, "effort": self.effort,
                    "yolo": self.yolo, "plan_file": self.plan_file, "git_ok": self.git_ok, "task_text": self.task_text[-4000:],
                    "archive_id": self.archive_id, "title": self.title, "created": self.created,
                    "last_used": self.last_used,
                    "messages": self.messages, "events": self.events[-REPLAY_MAX:], "seq": self.seq}
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = self.path().with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # private from the start
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(data, ensure_ascii=False))
            os.chmod(tmp, 0o600)
            tmp.replace(self.path())

    @classmethod
    def load(cls, name: str, default_ws: Path) -> "Session":
        p = STATE_DIR / f"{name}.json"
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return cls(name, default_ws)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if not (isinstance(data, dict) and isinstance(data.get("workspace") or "", str)
                and isinstance(data.get("messages") or [], list) and isinstance(data.get("events") or [], list)):
            # damaged: keep a private copy (the next save would replace it), start the session fresh
            if raw.strip():
                try:
                    keep = p.with_name(f"{p.name}.unreadable-{time.strftime('%Y%m%d-%H%M%S')}")
                    fd = os.open(keep, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(raw)
                except OSError:
                    pass
            return cls(name, default_ws)
        ws = Path(data.get("workspace") or default_ws)
        s = cls(name, ws if ws.is_dir() else default_ws)
        s.mode = data.get("mode") if data.get("mode") in ("act", "plan") else "act"
        s.effort = data.get("effort") if data.get("effort") in SESSION_EFFORTS else "auto"
        pf = data.get("plan_file")
        s.plan_file = pf if isinstance(pf, str) and Path(pf).is_file() else None
        s.yolo = data.get("yolo") is True             # YOLO stays on until it is turned off, also after restarts
        s.git_ok = data.get("git_ok") is True         # so the resume after a kill keeps the task's git go-ahead
        s.task_text = str(data.get("task_text") or "")
        aid = data.get("archive_id")
        s.archive_id = aid if isinstance(aid, str) and ARCHIVE_ID.match(aid) else None
        s.title = data.get("title") if isinstance(data.get("title"), str) else None
        s.created = data.get("created") if isinstance(data.get("created"), (int, float)) else None
        # what the model can be sent again: an assistant turn as saved (it may hold only tool calls), anything else
        # only with its text
        msgs = [m for m in data.get("messages") or [] if isinstance(m, dict) and (
            m.get("role") == "assistant" or (m.get("role") in ("system", "user", "tool")
                                             and isinstance(m.get("content"), (str, list))))]   # list: parts, e.g. images
        s.messages = msgs or s.messages
        system = {"role": "system", "content": cli.build_dl_system_prompt(s.workspace, s.mode, s.plan_file)}
        if s.messages[0].get("role") == "system":
            if not s.messages[0].get(cli.FROZEN_MARK):   # a frozen one is kept as sent (DL_SYSTEM_PROMPT_FROZEN)
                s.messages[0] = system
        else:
            s.messages.insert(0, system)
        s.events = [e for e in data.get("events") or [] if isinstance(e, dict)]
        seq = data.get("seq")
        used = [e["seq"] for e in s.events if type(e.get("seq")) is int]
        # never below a number already shown: the web app keys thinking blocks by it
        s.seq = max([seq if type(seq) is int else 0, len(s.events), *used])
        lu = data.get("last_used")                # a file from before 2026-12-05: the last turn's end event
        ends = [e.get("ts") for e in s.events if e.get("type") == "turn_end" and isinstance(e.get("ts"), (int, float))]
        s.last_used = lu if isinstance(lu, (int, float)) and not isinstance(lu, bool) else (max(ends) if ends else None)
        return s

    # ---------------------------------------------------------------- saved sessions
    def prompts(self) -> list[str]:
        """What the user asked in this conversation (not /commands or !shell), oldest first."""
        out = [e.get("text") or "" for e in self.events if e.get("type") == "user"]
        out = [t for t in out if t and not t.startswith(("/", "!"))]
        if not out:                              # the replay keeps the last events only: the messages have them all
            out = [m["content"] for m in self.messages[1:] if m.get("role") == "user" and isinstance(m.get("content"), str)]
        return out

    def auto_title(self) -> str:
        first = next(iter(self.prompts()), "")
        line = " ".join(first.split())
        return (line[:72] + "…") if len(line) > 72 else line

    def archive_current(self) -> str | None:
        """Keep this conversation in the saved list (under its old id when it was resumed); None when it is empty."""
        with self.lock:
            if not any(m.get("role") == "user" for m in self.messages[1:]):
                return None
            events = list(self.events)
            while events and (events[-1].get("type") == "state" or (       # the command that is archiving it
                    events[-1].get("type") == "user" and (events[-1].get("text") or "").startswith("/"))):
                events.pop()
            now = time.time()
            aid = self.archive_id or uuid.uuid4().hex[:8]
            data = {"id": aid, "title": self.title or self.auto_title() or "(untitled)", "renamed": bool(self.title),
                    "created": self.created or (events[0].get("ts") if events else None) or now, "updated": now,
                    "turns": len(self.prompts()), "workspace": str(self.workspace), "mode": self.mode,
                    "effort": self.effort, "plan_file": self.plan_file, "messages": self.messages,
                    "events": events[-REPLAY_MAX:], "seq": self.seq}
        archive_write(self.name, data)
        return aid

    def new_chat_due(self, text: str, now: float | None = None) -> float | None:
        """The seconds since the last turn ended, when the prompt `text` starts a new conversation (the user's rule,
        2026-12-05): NEW_CHAT_IDLE_S or more; a prompt, not a /command, a !shell, a "continue", the approved plan's
        start or the resume after a crash; a conversation with a message of the user's in it; no approved plan with
        open items; and, up to NEW_CHAT_ASKED_MAX_S, no "Execute this plan?" open and no short answer (short_answer)
        to the question Ray's last reply ended with.  None: the conversation goes on."""
        if NEW_CHAT_IDLE_S <= 0 or self.last_used is None:
            return None
        text = (text or "").strip()
        if (not text or text.startswith(("/", "!", RESUME_TEXT)) or text.lower() in CONTINUE_WORDS
                or text == EXECUTE_PLAN or text.startswith(EXECUTE_PLAN_FILE.split("{plan}")[0])):
            return None
        idle = (time.time() if now is None else now) - self.last_used
        if idle < NEW_CHAT_IDLE_S:
            return None
        with self.lock:
            if not any(m.get("role") == "user" for m in self.messages[1:]):
                return None
            plan = self.plan_summary()
            if plan and plan["open"]:
                return None
            if idle < NEW_CHAT_ASKED_MAX_S:
                if self.plan_offer:
                    return None
                last = next((m["content"] for m in reversed(self.messages) if m.get("role") == "assistant"
                             and isinstance(m.get("content"), str) and m["content"].strip()), "")
                if short_answer(text) and asks_user(last):
                    return None
        return idle

    def new_chat_after_idle(self, idle: float) -> None:
        """For a prompt that came `idle` seconds after the last turn (new_chat_due): save the conversation and start a
        new one, as /clear does, keeping the prompts queued behind it."""
        title = self.title or self.auto_title()
        kept = self.archive_current()
        self.reset(keep_queue=True)
        self.notice(f"New conversation: {idle_words(idle)} since the last turn."
                    + (f" The last one is saved as \"{title or '(untitled)'}\": /resume 1 brings it back." if kept else ""))

    def snapshot_before_handoff(self, part: int) -> str | None:
        """Save a pre-handoff snapshot of this stretch to /sessions while keeping the live conversation continuous."""
        old_id, old_title = self.archive_id, self.title
        base = self.title or self.auto_title() or "(untitled)"
        try:
            self.archive_id = uuid.uuid4().hex[:8]
            self.title = f"{base} (handoff #{part})"
            return self.archive_current()
        finally:
            self.archive_id, self.title = old_id, old_title

    # ---------------------------------------------------------------- rewind, edit, branch
    def prompt_events(self) -> list[dict]:
        """This conversation's prompts that can be gone back to: the user events that are not /commands or !shell,
        oldest first (numbered from 1 in /prompts)."""
        return [e for e in self.events if e.get("type") == "user" and type(e.get("seq")) is int
                and (e.get("text") or "") and not e["text"].startswith(("/", "!"))]

    def find_prompt(self, ref: str) -> dict | None:
        """`N` (the prompt's number in /prompts) or `@seq` (its event, as the web app sends) -> the user event."""
        ref = (ref or "").strip()
        prompts = self.prompt_events()
        if ref.startswith("@") and ref[1:].isdigit():
            return next((e for e in prompts if e["seq"] == int(ref[1:])), None)
        if ref.isdigit() and 1 <= int(ref) <= len(prompts):
            return prompts[int(ref) - 1]
        return None

    def cut_before(self, ev: dict, dry_run: bool = False) -> str | None:
        """Go back to just before prompt event `ev`: it and everything after it leave the conversation, the
        model's messages included.  Returns why it cannot (None when done)."""
        handoff_part, _, _, _ = cli._prior_handoff(self.messages)
        if handoff_part > 0:
            handoff_seq = max((m.get("dl_handoff_seq") or 0 for m in self.messages if isinstance(m, dict)), default=0)
            if not handoff_seq:
                handoff_seq = max((e.get("seq") or 0 for e in self.events
                                   if e.get("type") == "notice" and "handoff #" in (e.get("text") or "").lower()),
                                  default=0)
            if isinstance(ev.get("seq"), int) and ev["seq"] <= handoff_seq:
                return (f"that prompt is from before session handoff #{handoff_part} "
                        f"(archived in /sessions as \"handoff #{handoff_part}\"); "
                        f"use /sessions and /resume to go back to the full pre-handoff conversation")
        at = next((i for i, m in enumerate(self.messages) if m.get("role") == "user" and m.get("dl_turn") == ev["seq"]),
                  None)
        if at is None:
            # a prompt from before the marks: the newest unmarked user message holding its first line.  The message
            # is not the bare prompt: with_now() puts "[Now: ...]" first, @files are expanded, a picture makes it a
            # list of parts (2026-10-27: "how are you?" was not found as "[Now: ...]\nhow are you?")
            head = next((ln.strip() for ln in (ev.get("text") or "").splitlines() if ln.strip()), "")[:200]

            def text_of(m: dict) -> str:
                c = m.get("content")
                return c if isinstance(c, str) else " ".join(p.get("text") or "" for p in c if isinstance(p, dict)) \
                    if isinstance(c, list) else ""
            at = next((i for i in range(len(self.messages) - 1, 0, -1) if head
                       and self.messages[i].get("role") == "user" and self.messages[i].get("dl_turn") is None
                       and head in text_of(self.messages[i])), None)
        if at is None or at < 1:
            return ("that prompt is no longer in the model's context (trimmed from a long conversation), so the "
                    "session cannot go back to it")
        if dry_run:
            return None
        with self.lock:
            cut = self.messages[at:]
            self.messages = self.messages[:at]
            k = next(i for i, e in enumerate(self.events) if e is ev)
            self.events = self.events[:k]
            self._open_block = None
            self.plan_offer = None
            kept = self._keep_start(cut)
        if not kept:
            self._system()
        return None

    def _keep_start(self, cut: list[dict]) -> bool:
        """After a cut (/rewind, /edit, /branch): keep a frozen system prompt and its tool header, so the conversation's
        start stays what the engine saved (no read from the start).  The tools shown later count only while their notes
        are still in the conversation.  Not when a memory note was cut: the prompt's record of what the model was told
        about memory would be ahead of what it still sees, so the system prompt is built again as before."""
        head = self.messages[0] if self.messages else None
        if not isinstance(head, dict) or head.get("role") != "system" or not head.get(dl_prompt.FROZEN_MARK):
            return False

        def text(m) -> str:
            c = m.get("content") if isinstance(m, dict) else None
            return c if isinstance(c, str) else " ".join(p.get("text") or "" for p in c if isinstance(p, dict)) \
                if isinstance(c, list) else ""
        if any("<memory_update>" in text(m) for m in cut):
            return False
        if isinstance(head.get(dl_prompt.TOOLS_HEAD), list):
            head[dl_prompt.TOOLS_LATE] = dl_prompt.noted_tools(self.messages)
        return True

    def redraw(self, title: str = "") -> None:
        with self.lock:
            for q in list(self.clients):
                q.put({"type": "restored", "events": list(self.events), "title": title})

    def go_back(self, cmd: str, arg: str) -> str | None:
        """/rewind N, /edit N <text>, /branch N [text]; returns a prompt to run next, or None."""
        ref, _, text = arg.partition(" ")
        text = text.strip()
        ev = self.find_prompt(ref)
        if ev is None:
            n = len(self.prompt_events())
            self.notice(f"Usage: {cmd} N" + (" <new prompt>" if cmd == "/edit" else " [new prompt]" if cmd == "/branch"
                                                 else "") + f" - N from 1 to {n} (/prompts lists them)." if n
                        else "This conversation has no prompt to go back to.", "warn")
            return None
        if cmd == "/edit" and not text:
            self.notice("Usage: /edit N <new prompt>", "warn")
            return None
        old = ev.get("text") or ""
        kept = None
        if cmd == "/branch":                          # the whole conversation stays in /sessions as it is
            why = self.cut_before(ev, dry_run=True)
            if why:
                self.notice(f"Cannot {cmd[1:]}: {why}.", "warn")
                return None
            kept = self.archive_current()
        why = self.cut_before(ev)
        if why:
            self.notice(f"Cannot {cmd[1:]}: {why}.", "warn")
            return None
        if cmd == "/branch":
            parent = self.title or (archive_read(self.name, kept) or {}).get("title") if kept else self.title
            self.archive_id, self.created = None, time.time()
            self.title = f"{parent} (branch)" if parent else None
        self.redraw(self.title or self.auto_title())
        short = (old[:60] + "…") if len(old) > 60 else old
        if cmd == "/rewind":
            self.notice(f"Rewound to before \"{short}\"; it and everything after it are gone. Type the prompt again, "
                        "or a different one.")
        elif cmd == "/branch":
            self.notice(f"Branched before \"{short}\": the whole conversation is kept in /sessions"
                        + (", and this branch goes on with the new prompt." if text else "; type the next prompt."))
        else:
            self.notice(f"Edited prompt (was \"{short}\"); the answers after it were removed.")
        # the client that asked gets the old prompt back in its input box (rewind, branch without a new prompt)
        self.emit({"type": "rewound", "text": old, "cmd": cmd, "origin": getattr(self, "_turn_origin", "")})
        if text:                                      # the new prompt is a turn of its own: shown, and markable
            self.emit({"type": "user", "text": text, "origin": getattr(self, "_turn_origin", "")})
            self._turn_seq = self.seq
        self.emit_state()
        return text or None

    def reset(self, keep_queue: bool = False) -> None:
        self.plan_file = None
        self.task_text = ""                      # a new conversation carries no earlier request's words
        self.archive_id = self.title = self.created = None
        self.messages = [{"role": "system", "content": cli.build_dl_system_prompt(self.workspace, self.mode)}]
        with self.lock:
            self.events = []
            if not keep_queue:                   # the new conversation after a pause keeps what was queued behind it
                self.queue = []
        self.emit({"type": "cleared"})
        self.mcp.close()                         # a new conversation starts with only the default servers

    def resume(self, aid: str) -> str:
        data = archive_read(self.name, aid)
        if data is None:
            return "warn"
        kept = self.archive_current()
        ws = Path(data.get("workspace") or self.workspace)
        self.workspace = ws if ws.is_dir() else self.workspace
        self.mode = data.get("mode") if data.get("mode") in ("act", "plan") else "act"
        self.effort = data.get("effort") if data.get("effort") in SESSION_EFFORTS else self.effort
        pf = data.get("plan_file")
        self.plan_file = pf if isinstance(pf, str) and Path(pf).is_file() else None
        msgs = [m for m in data.get("messages") or [] if isinstance(m, dict) and m.get("role")]
        self.messages = msgs or [{"role": "system", "content": ""}]
        if self.messages[0].get("role") != "system":
            self.messages.insert(0, {"role": "system", "content": ""})
        self._system()
        self.archive_id = aid
        self.task_text = ""
        self.title = data.get("title") if data.get("renamed") else None
        self.created = data.get("created")
        self.mcp.close()
        events = [e for e in data.get("events") or [] if isinstance(e, dict)]
        with self.lock:
            self._open_block = None
            self.events = events
            used = [e["seq"] for e in events if type(e.get("seq")) is int]
            self.seq = max([self.seq, *used])
            for q in list(self.clients):          # every client draws the resumed conversation as a replay
                q.put({"type": "restored", "events": list(events), "title": data.get("title") or ""})
        archive_take(self.name, aid, deleted=False)          # it is the live conversation now
        self.notice(f"Resumed \"{data.get('title') or '(untitled)'}\" ({len(self.prompts())} prompts, "
                    f"{self.mode} mode, {self.workspace})."
                    + (" The conversation before it is in /sessions." if kept else ""))
        self.emit_state()
        return "info"

    # ---------------------------------------------------------------- approvals
    def approve(self, kind: str, summary: str, reason: str, cancel: threading.Event | None = None) -> bool:
        """The dl_cli approver: ask every attached client, wait for the first answer.  `cancel`: what stops the
        wait (default this session's; a scheduled job passes its own, so an old interrupt here cannot deny it)."""
        cancel = self.cancel if cancel is None else cancel
        aid = uuid.uuid4().hex[:10]
        ev = threading.Event()
        with self.lock:
            self.pending[aid] = {"event": ev, "ok": False, "kind": kind, "summary": summary, "reason": reason}
        self.emit({"type": "approval_request", "id": aid, "kind": kind, "summary": summary, "reason": reason})
        deadline = time.time() + APPROVAL_TIMEOUT
        while not ev.wait(0.5):
            if cancel.is_set() or time.time() > deadline:
                break
        with self.lock:
            ok = self.pending.pop(aid, {}).get("ok", False)
        self.emit({"type": "approval_resolved", "id": aid, "ok": ok})
        return ok

    def answer(self, aid: str, ok: bool) -> bool:
        if aid and aid == self.plan_offer:
            self.plan_offer = None
            self.emit({"type": "approval_resolved", "id": aid, "ok": ok})
            if ok:
                self.submit("/act")
            return True
        with self.lock:
            p = self.pending.get(aid)
            if not p:
                return False
            p["ok"] = ok
            p["event"].set()
        return True

    def interrupt(self, promote_id: str = "") -> None:
        with self.lock:
            if promote_id:
                idx = next((i for i, q in enumerate(self.queue) if q["id"] == promote_id), None)
                if idx:
                    self.queue.insert(0, self.queue.pop(idx))
        if self.busy:
            self.cancel.set()
            with self.lock:
                for p in self.pending.values():
                    p["event"].set()

    # ---------------------------------------------------------------- input
    def device_of(self, origin: str | None) -> str:
        """Where a prompt was typed (phone, pc or remote): what the server said for this origin, else the Ray app's
        origins are the phone and the rest (the terminal on this PC) the PC."""
        return self.devices.get(origin or "") or cli.device_of(origin or "")

    def submit(self, text: str, origin: str = "", effort: str | None = None, voice: bool = False) -> dict:
        text = (text or "").strip()
        if not text:
            return {"queued": False}
        cmd_word, _, cmd_arg = text.partition(" ")
        if cmd_word.lower() == "/queue":                  # /queue works right away even while a turn is running
            self.emit({"type": "user", "text": text, "origin": origin, "voice": voice})
            self._queue_command(cmd_arg.strip())
            return {"queued": False}
        with self.lock:
            if self.busy:
                item = {"id": uuid.uuid4().hex[:8], "text": text, "origin": origin, "effort": effort,
                        "voice": voice, "ts": time.time()}
                self.queue.append(item)
                pos = len(self.queue)
                self.emit_state()
                return {"queued": True, "id": item["id"], "position": pos}
            self.busy = True
            self.cancel.clear()
            new_chat = self.new_chat_due(text)       # before the offer below is answered: it is Ray's open question
            if self.plan_offer:                       # a new prompt replaces the open "Execute this plan?"
                self.emit({"type": "approval_resolved", "id": self.plan_offer, "ok": False})
                self.plan_offer = None
        threading.Thread(target=self._run, args=(text, origin, effort, voice, new_chat), daemon=True).start()
        return {"queued": False}

    def queue_remove(self, ref: str) -> dict | None:
        """Remove a queued item by id or 1-based index ('all' clears all). Returns the removed item, or None."""
        ref = (ref or "").strip()
        if not ref:
            return None
        with self.lock:
            if ref in ("all", "clear"):
                if not self.queue:
                    return None
                first = dict(self.queue[0])
                self.queue.clear()
                self.emit_state()
                return first
            idx = next((i for i, q in enumerate(self.queue) if q["id"] == ref), None)
            if idx is None and ref.isdigit() and 1 <= int(ref) <= len(self.queue):
                idx = int(ref) - 1
            if idx is None:
                return None
            removed = self.queue.pop(idx)
            self.emit_state()
            return removed

    def _queue_command(self, arg: str) -> None:
        sub, _, rest = arg.partition(" ")
        sub, rest = sub.strip().lower(), rest.strip()
        if sub in ("", "list"):
            with self.lock:
                items = list(self.queue)
            if not items:
                self.notice("No queued messages.")
            else:
                lines = [f"{i:>3}. {' '.join(q['text'].split())[:100]}  ·  {q['id']}"
                         for i, q in enumerate(items, 1)]
                self.output("/queue", "\n".join(lines) + "\n\n/queue rm N removes one · /queue clear removes all")
            return
        if sub in ("clear", "off"):
            with self.lock:
                n = len(self.queue)
                self.queue.clear()
            self.notice(f"Cleared {n} queued message(s)." if n else "No queued messages.")
            self.emit_state()
            return
        if sub in ("rm", "del", "delete", "cancel") and rest:
            removed = self.queue_remove(rest)
            if removed:
                self.notice(f"Removed from queue: {removed['text'][:80]}")
            else:
                self.notice(f"No queued message {rest!r}: /queue lists them.", "warn")
            return
        if sub.isdigit():
            removed = self.queue_remove(sub)
            if removed:
                self.notice(f"Removed from queue: {removed['text'][:80]}")
                return
        self.notice("Usage: /queue [list | rm N | clear]", "warn")

    def _take_queued(self, current_ws: Path, current_effort: str | None, ctx: dict) -> dict | None:
        """Pick up queued /yolo, /effort or user prompts between tool rounds (or before finish checks)."""
        with self.lock:
            if self.cancel.is_set() or not self.queue:
                return None
            setting_items: list[dict] = []
            while self.queue:
                head = self.queue[0]["text"].strip()
                cmd, _, _ = head.partition(" ")
                if cmd.lower() not in ("/yolo", "/effort"):
                    break
                setting_items.append(self.queue.pop(0))
            prompt_items: list[dict] = []
            while self.queue:
                head = self.queue[0]["text"].strip()
                low = head.lower()
                is_cont = (low in ("/continue", "continue", "keep going", "go on", "proceed")
                           or low.startswith("/continue "))
                if head.startswith(("/", "!")) and not is_cont:
                    break
                prompt_items.append(self.queue.pop(0))
        if not setting_items and not prompt_items:
            return None
        for item in setting_items:
            self.emit({"type": "user", "text": item["text"], "origin": item["origin"], "voice": item["voice"],
                       "queued": True})
            self._turn_seq = self.seq
            self._turn_origin = item["origin"]
            self._command(item["text"])
            ctx["yolo"] = self.yolo
            if item["text"].strip().lower().startswith("/effort"):
                ctx["effort_auto"] = self.effort == "auto"
                if self.effort != "auto":
                    ctx["effort"] = self.effort
                    ctx["reasoning_budget_tokens"] = 0
        eff_rank = {"none": 0, "low": 1, "medium": 2, "high": 3}
        for item in prompt_items:
            text = item["text"]
            low = text.strip().lower()
            if low in ("/continue", "continue", "keep going", "go on", "proceed"):
                prompt = cli.CONTINUE_PROMPT
            elif low.startswith("/continue "):
                prompt = text.partition(" ")[2].strip() or cli.CONTINUE_PROMPT
            else:
                prompt = text
            self.emit({"type": "user", "text": text, "origin": item["origin"], "voice": item["voice"], "queued": True})
            self._turn_seq = self.seq
            self._turn_origin = item["origin"]
            turn_effort = item["effort"] or self.effort
            effort_auto = not item["effort"] and self.effort == "auto"
            if effort_auto:
                last_reply = next((m.get("content") or "" for m in reversed(self.messages)
                                   if m.get("role") == "assistant" and isinstance(m.get("content"), str)), "")
                level, reason = dl_effort.pick(prompt, voice=item["voice"], mode=self.mode, last_reply=last_reply)
                if current_effort in eff_rank and eff_rank.get(level, 0) < eff_rank[current_effort]:
                    level = current_effort
                budget = dl_effort.budget_for(level)
                self.last_auto = (level, reason)
                resolved_effort = level
                resolved_budget = budget
            else:
                resolved_effort = turn_effort
                resolved_budget = 0
                reason = None
            current_effort = resolved_effort
            self.messages.append({"role": "user", "dl_turn": self._turn_seq,
                                  "content": cli.build_user_message_content(prompt, current_ws, voice=item["voice"],
                                                                            thinking=resolved_effort != "none",
                                                                            device=self.device_of(item.get("origin")),
                                                                            charts=item.get("origin") != "ray-android")})
            try:
                self.save()
            except OSError:
                pass
            if self.mcp.active:
                self.mcp.route(prompt, origin=item.get("origin") or "")
            if dl_mcp.call_context():
                dl_mcp.CALL.ctx = {**dl_mcp.call_context(), "workspace": current_ws, "yolo": self.yolo,
                                   "request_time": time.time()}
            ctx["user_text"] = prompt
            ctx["git_ok"] = self._git_for(prompt, queued=True)
            ctx["task_text"] = self.task_text
            ctx["voice"] = item["voice"]
            ctx["effort"] = resolved_effort
            ctx["effort_auto"] = effort_auto
            ctx["reasoning_budget_tokens"] = resolved_budget
            ctx["effort_reason"] = reason
        self.emit_state()
        return {"settings": bool(setting_items), "prompts": len(prompt_items)}

    def _git_for(self, prompt: str, queued: bool = False) -> bool:
        """Whether this turn may use git (the user's choice, 2026-11-15): its words ask for git, or it only carries on
        the task that did - "continue", the resume after a kill, a message queued while that task runs.  Any other
        new request needs the word again."""
        follow = (queued or prompt == cli.CONTINUE_PROMPT or prompt.startswith(RESUME_TEXT)
                  or prompt == EXECUTE_PLAN or prompt.startswith(EXECUTE_PLAN_FILE.split("{plan}")[0]))
        self.git_ok = bool(cli.ASKS_FOR_GIT.search(prompt)) or (follow and self.git_ok)
        # the same carry-over for every words-rule: a follow-up keeps the task's words, a new request starts afresh;
        # a few words right after a turn ("algorithm" after "play music") keep them too, but not git's permission
        last = getattr(self, "last_used", None)
        brief = not queued and brief_follow_up(prompt, None if last is None else time.time() - last)
        self.task_text = (f"{self.task_text}\n{prompt}" if (follow or brief) and self.task_text else prompt)[-4000:]
        return self.git_ok

    def _marker(self) -> Path:
        return RUN_DIR / f"{self.name}.json"

    def _round_done(self) -> None:
        """After every tool round: save the conversation and refresh the running marker's time, so a turn that has
        been working for longer than RESUME_MAX_AGE_S is still resumed after a kill (the limit is for stale markers)."""
        self.save()
        text = getattr(self, "_running_text", None)
        if text is not None and self._marker().is_file():
            self._mark_running(text)

    def _mark_running(self, text: str) -> None:
        self._running_text = text
        try:
            RUN_DIR.mkdir(parents=True, exist_ok=True)
            self._marker().write_text(json.dumps({"session": self.name, "workspace": str(self.workspace),
                                                  "text": text[:300], "ts": time.time(),
                                                  "resumed": text.startswith(RESUME_TEXT)}), encoding="utf-8")
        except OSError:
            pass

    def _clear_running(self) -> None:
        try:
            self._marker().unlink(missing_ok=True)
        except OSError:
            pass

    def resume_later(self, why: str) -> None:
        """Send RESUME_TEXT after RESUME_DELAY_S (the engine reloads on the request itself)."""
        self.notice(f"♻️ {why}; resuming the task in {int(RESUME_DELAY_S)} s (once).", "warn")
        cut = getattr(self, "_cut_text", "")
        self._cut_text = ""
        msg = f"{RESUME_TEXT}\n\nCut-off request: {cut}" if cut else RESUME_TEXT

        def go():
            time.sleep(RESUME_DELAY_S)
            self.submit(msg, origin="dl-ai-resume")
        threading.Thread(target=go, daemon=True).start()

    def _run(self, text: str, origin: str, effort: str | None = None, voice: bool = False,
             new_chat_idle: float | None = None) -> None:
        queued_turn = False
        resume = None
        if new_chat_idle is not None:                 # new_chat_due, decided in submit
            try:
                self.new_chat_after_idle(new_chat_idle)
            except Exception as e:                    # not saved: the prompt runs in the conversation it came to
                self.emit({"type": "error", "text": f"could not start a new conversation: {e}"})
        while True:
            self._mark_running(text)
            self.emit({"type": "user", "text": text, "origin": origin, "voice": voice,
                       **({"queued": True} if queued_turn else {})})
            self._turn_seq = self.seq                 # this prompt's event: its user message carries it (/rewind)
            self._turn_origin = origin
            self.emit_state()
            try:
                prompt = self._command(text)
                if prompt is not None:
                    self._agent(prompt, effort, voice)
            except Exception as e:                    # a turn's failure never takes the daemon down
                self.emit({"type": "error", "text": str(e)})
                if cli.TRANSIENT_ENGINE_ERR.search(str(e)) and not text.startswith(RESUME_TEXT) and not self.cancel.is_set():
                    resume = "The engine stopped mid-turn (likely out of RAM) and did not come back in time"
                elif self.messages and self.messages[-1].get("role") == "user":
                    self.messages.pop()
            with self.lock:
                if not self.queue:
                    self.busy = False
                    self.last_used = time.time()      # the pause before the next prompt counts from here
                    break
                nxt = self.queue.pop(0)
                self.cancel.clear()
                if self.plan_offer:                   # a queued prompt replaces the open "Execute this plan?"
                    self.emit({"type": "approval_resolved", "id": self.plan_offer, "ok": False})
                    self.plan_offer = None
            try:
                self.save()
            except OSError:
                pass
            self.emit({"type": "turn_end"})
            text, origin, effort, voice = nxt["text"], nxt["origin"], nxt["effort"], nxt["voice"]
            queued_turn = True
        self._clear_running()
        try:
            self.save()
        except OSError as e:
            self.emit({"type": "error", "text": f"could not save the session: {e}"})
        self.emit({"type": "turn_end"})
        self.emit_state()
        if resume:
            self.resume_later(resume)

    def _system(self) -> None:
        self.messages[0] = {"role": "system", "content": cli.build_dl_system_prompt(self.workspace, self.mode,
                                                                                   self.plan_file)}

    def _transcript(self, prompt: str, out: str) -> None:
        self.messages.append({"role": "user", "content": prompt})
        self.messages.append({"role": "assistant", "content": plain(out)})

    def _agent(self, prompt: str, effort: str | None = None, voice: bool = False) -> None:
        # what built-ins (schedule, deepl, proton) need to know about this turn; the user asked "now"
        dl_mcp.CALL.ctx = {"workspace": self.workspace, "yolo": self.yolo, "request_time": time.time(),
                           "registry": self.mcp, "job": getattr(self, "job_id", None)}
        turn_effort = effort or self.effort                 # a turn's own level (a spoken prompt: none) wins
        effort_auto = not effort and self.effort == "auto"
        if effort_auto:
            last_reply = next((m.get("content") or "" for m in reversed(self.messages)
                               if m.get("role") == "assistant" and isinstance(m.get("content"), str)), "")
            level, reason = dl_effort.pick(prompt, voice=voice, mode=self.mode, last_reply=last_reply)
            budget = dl_effort.budget_for(level)
            self.last_auto = (level, reason)
            self.notice(dl_effort.describe_pick(level, reason, budget))
            resolved_effort = level
            resolved_budget = budget
        else:
            resolved_effort = turn_effort
            resolved_budget = 0
            reason = None
        self.messages.append({"role": "user", "dl_turn": getattr(self, "_turn_seq", None),
                              "content": cli.build_user_message_content(prompt, self.workspace, voice=voice,
                                                                        thinking=resolved_effort != "none",
                                                                        device=self.device_of(getattr(self, "_turn_origin", "")),
                                                                        charts=getattr(self, "_turn_origin", "") != "ray-android")})
        try:
            self.save()
        except OSError:
            pass
        ctx = {"workspace": self.workspace, "messages": self.messages, "mode": self.mode, "yolo": self.yolo,
               "plan_file": self.plan_file,
               "effort": resolved_effort,
               "effort_auto": effort_auto,
               "reasoning_budget_tokens": resolved_budget,
               "effort_reason": reason, "git_ok": self._git_for(prompt), "task_text": self.task_text,
               "emit": self.emit, "cancel": self.cancel, "approve": self.approve, "mcp": self.mcp, "user_text": prompt,
               "origin": getattr(self, "_turn_origin", "") or "",   # the client's servers (the phone's) turn on by it
               "voice": voice, "session": self,
               "on_round": self._round_done,
               "on_handoff": lambda _msgs, part: self.snapshot_before_handoff(part)}
        ctx["take_queued"] = lambda ws, eff: self._take_queued(ws, eff, ctx)
        new_ws = cli.execute_agent_loop(messages=self.messages, url=cli.DEFAULT_URL, api_key=cli.DEFAULT_API_KEY,
                                        workspace=self.workspace, mode=self.mode,
                                        session_context=ctx)
        if ctx.get("plan_file") != self.plan_file:          # the done check found it complete
            self.plan_file = ctx.get("plan_file")
            self.emit_state()
        if new_ws != self.workspace:
            self.workspace = new_ws
            self.emit_state()
        if (self.mode == "plan" and not self.cancel.is_set() and self.messages
                and self.messages[-1].get("role") == "assistant" and cli.dl_advisor is not None):
            # the DeepSeek helper (DL_ADVISOR=1): Pro reviews the finished plan once; Ray revises it before the card
            plan = str(self.messages[-1].get("content") or "")
            note = cli.dl_advisor.Advisor(ctx).review_plan(self.mcp, plan, approve=self.approve, emit=self.emit)
            if note and not self.cancel.is_set():
                self.messages.append({"role": "user", "content": note})
                cli.execute_agent_loop(messages=self.messages, url=cli.DEFAULT_URL, api_key=cli.DEFAULT_API_KEY,
                                       workspace=self.workspace, mode=self.mode, session_context=ctx)
        if (self.mode == "plan" and not self.cancel.is_set() and self.messages
                and self.messages[-1].get("role") == "assistant"
                and not str(self.messages[-1].get("content") or "").strip()):
            # 2026-12-10 Qwen4 replay: the thinking ran to its budget and the answer was empty, yet the card asked
            # "Execute this plan?" for nothing
            self.notice("Plan Mode ended without a plan (the answer was empty); /continue asks for it again.", "warn")
        elif (self.mode == "plan" and not self.cancel.is_set() and self.messages
                and self.messages[-1].get("role") == "assistant"):
            self.plan_offer = uuid.uuid4().hex[:10]
            self.emit({"type": "approval_request", "id": self.plan_offer, "kind": "plan",
                       "summary": "Execute this plan?", "reason": "switches to Act Mode and runs it"})

    def _command(self, text: str) -> str | None:
        """Run a /command or !shell; returns the prompt for the agent, or None when handled here."""
        if text.startswith("!"):
            cmd = text[1:].strip()
            out = cli.dispatch_dl_tool("run_command", {"CommandLine": cmd}, self.workspace, mode="act",
                                       session_context={"yolo": self.yolo, "approve": self.approve})
            self.output(f"$ {cmd}", out)
            return None
        low = text.strip().lower()
        if low in CONTINUE_WORDS:
            return cli.CONTINUE_PROMPT
        if not text.startswith("/"):
            return text
        cmd, _, arg = text.partition(" ")
        arg = arg.strip()
        if cmd in ("/act", "/execute"):
            saved = cli.save_approved_plan(self.messages, self.workspace) if self.mode == "plan" else None
            if saved:
                self.plan_file = str(saved)
                self.notice(f"Plan saved to {saved.name}; the agent works from it and ticks its Progress checklist.")
            self.mode = "act"
            self._system()
            self.emit_state()
            if arg:
                return arg
            return EXECUTE_PLAN_FILE.format(plan=saved.name) if saved else EXECUTE_PLAN
        if cmd == "/planfile":
            if arg.lower() in ("off", "none", "clear"):
                self.plan_file = None
                self.notice("No active plan: the done check is off for this session.")
            elif arg:
                p = Path(arg).expanduser()
                p = p if p.is_absolute() else (self.workspace / p)
                if not p.is_file():
                    self.notice(f"No such file: {p}", "warn")
                    return None
                self.plan_file = str(p.resolve())
                _, open_items, done_items, _ = cli.plan_progress(p)
                self.notice(f"Active plan: {p.name} ({len(done_items)} done, {len(open_items)} open)."
                            + ("" if open_items or done_items else " It has no Progress checklist yet; the agent "
                               "is asked to add one."))
            else:
                self.notice(f"Active plan: {self.plan_file or 'none'}. /planfile <path> sets it, /planfile off "
                            "clears it.")
            self._system()
            self.emit_state()
            return None
        if cmd == "/plan":
            if not arg and self.mode == "plan":
                self.mode = "act"
                self._system()
                self.notice("Plan Mode off - Act Mode.")
                return None
            self.mode = "plan"
            self._system()
            self.emit_state()
            if not arg:
                self.notice("Plan Mode: read-only research and design. Ask for a plan.")
                return None
            return arg
        if cmd == "/continue":
            return arg or cli.CONTINUE_PROMPT
        if cmd == "/effort":
            if arg in ("", "show"):
                if self.effort == "auto":
                    if getattr(self, "last_auto", None):
                        lev, reas = self.last_auto
                        self.notice(f"Thinking level: auto (chosen for each prompt). Last one: "
                                    f"{dl_effort.LEVEL_WORDS.get(lev, lev)}, because {dl_effort.pick_why(reas)}.")
                    else:
                        self.notice("Thinking level: auto (default)")
                else:
                    self.notice(f"Thinking level: {self.effort or 'the Chat settings (' + cli.chat_settings_summary() + ')'}")
                return None
            if arg not in SESSION_EFFORTS and arg != "default":
                self.notice(f"Usage: /effort {'|'.join(SESSION_EFFORTS)}|default", "warn")
                return None
            self.effort = "auto" if arg == "default" else arg
            if self.effort != "auto":
                self.last_auto = None
            self.notice(f"Thinking level for this session: {self.effort or 'the Chat settings'}")
            self.emit_state()
            return None
        if cmd == "/yolo":
            self.yolo = not self.yolo
            self.notice("YOLO on: nothing asks any more, sending email included, until you turn it off "
                        "(also after restarts; jobs scheduled now run without asking too)." if self.yolo
                        else "Approvals back on.", "warn" if self.yolo else "info")
            self.emit_state()
            return None
        if cmd == "/handoff":
            active_tools = cli.get_active_tools(self.workspace, mode=self.mode, registry=self.mcp)
            stats = cli.handoff_session(
                self.messages, active_tools, limit=0, target=12000, ws=self.workspace,
                url=cli.DEFAULT_URL, api_key=cli.DEFAULT_API_KEY, plan_file=self.plan_file, force=True,
                in_session=True, on_handoff=lambda _msgs, part: self.snapshot_before_handoff(part),
            )
            self._system()
            self.save()
            self.emit_state()
            if stats and stats.get("handoff"):
                self.notice(
                    f"Handoff #{stats['handoff']} saved to {stats['diary']}: "
                    f"{stats['before'] / 1000:.0f}k → {stats['after'] / 1000:.0f}k tokens "
                    f"({stats['removed']} earlier messages archived into clean session)."
                )
            else:
                self.notice("Session is already short; nothing needed to hand off.")
            return arg or None
        if cmd in ("/clear", "/reset", "/new"):
            title = self.title or self.auto_title()
            kept = self.archive_current()
            self.reset()
            self.notice(f"New conversation ({self.mode} mode)."
                        + (f" The last one is saved as \"{title or '(untitled)'}\": /sessions lists it, /resume 1 "
                           "brings it back." if kept else ""))
            self.emit_state()
            return None
        if cmd in ("/rewind", "/edit", "/branch"):
            return self.go_back(cmd, arg)
        if cmd == "/queue":
            self._queue_command(arg)
            return None
        if cmd == "/prompts":
            ps = self.prompt_events()
            self.output("/prompts", "\n".join(f"{i:>3}. {' '.join((e.get('text') or '').split())[:100]}"
                                               for i, e in enumerate(ps, 1))
                        + "\n\n/edit N <new prompt> · /rewind N · /branch N [new prompt]" if ps
                        else "No prompts in this conversation yet.")
            return None
        if cmd == "/sessions":
            self.output("/sessions" + (f" {arg}" if arg else ""), archive_list_text(self.name, arg))
            return None
        if cmd == "/resume":
            aid = archive_resolve(self.name, arg) if arg else None
            if not aid:
                self.notice("Usage: /resume N (the number /sessions shows) or its id." if not arg
                            else f"No saved conversation {arg!r}: /sessions lists them.", "warn")
                return None
            self.resume(aid)
            return None
        if cmd == "/rename":
            ref, _, rest = arg.partition(" ")
            aid = archive_resolve(self.name, ref) if rest.strip() else None
            if aid:
                ok = archive_rename(self.name, aid, rest)
                self.notice(f"Renamed saved conversation {ref} to \"{' '.join(rest.split())}\"." if ok
                            else "Give it a title: /rename N <title>.", "info" if ok else "warn")
            elif arg:
                self.title = " ".join(arg.split())[:120]
                self.notice(f"This conversation is now \"{self.title}\".")
            else:
                self.notice("Usage: /rename <title> (this conversation) or /rename N <title> (a saved one).", "warn")
            self.emit_state()
            return None
        if cmd == "/delete":
            aid = archive_resolve(self.name, arg) if arg else None
            if not aid:
                self.notice("Usage: /delete N (the number /sessions shows)." if not arg
                            else f"No saved conversation {arg!r}: /sessions lists them.", "warn")
                return None
            title = (archive_read(self.name, aid) or {}).get("title") or aid
            archive_take(self.name, aid, deleted=True)
            self.notice(f"Deleted \"{title}\" from the saved list (a copy stays in "
                        f"{_archive_folder(self.name) / '.deleted'}).")
            self.emit_state()
            return None
        if cmd == "/mcp":
            self.output("/mcp", self.mcp.command(arg))
            return None
        if cmd == "/schedule":
            self.output("/schedule", schedule_command(arg, self.workspace, self.yolo))
            return None
        if cmd == "/think":
            self.notice("/think is gone: the CLI follows the web app's Chat settings "
                        f"({cli.chat_settings_summary()}). Change them under Chat > Settings, or set this "
                        "session's own level with /effort none|low|medium|high|auto.")
            return None
        if cmd == "/cd":
            cand = Path(arg or str(Path.home())).expanduser()
            cand = (self.workspace / cand).resolve() if not cand.is_absolute() else cand.resolve()
            cand.mkdir(parents=True, exist_ok=True)
            if not cand.is_dir():
                self.emit({"type": "error", "text": f"{cand} is not a directory"})
                return None
            self.workspace = cand
            self._system()
            label = self.memory_label()
            store = cli.memory_store()
            self.notice(f"Working directory: {cand}" + (f" · project memory {label.split(' · ')[-1]}" if store
                                                         else f" · wiki {label}" if label else " · no wiki"))
            return None
        if cmd in ("/status", "/model"):
            out = cli.check_status(cli.DEFAULT_URL, cli.DEFAULT_API_KEY)
            self.output("Strata engine", out)
            self._transcript(text, out)
            return None
        if cmd in ("/health", "/sys"):
            stats = get_system_health(cli.DEFAULT_URL, cli.DEFAULT_API_KEY)
            card = format_health_card(stats)
            self.emit({"type": "health", "data": stats, "ansi": card, "text": plain(card)})
            self._transcript(text, card)
            return None
        if cmd in ("/exa", "/search"):
            if not arg:
                self.notice("Usage: /exa <query>")
                return None
            out = cli.tool_exa_web_search({"query": arg})
            self.output(f"Exa: {arg}", out)
            self._transcript(text, out)
            return None
        if cmd in ("/context7", "/docs"):
            if not arg:
                self.notice("Usage: /context7 <library>")
                return None
            out = cli.tool_context7_resolve({"libraryName": arg})
            self.output(f"Context7: {arg}", out)
            self._transcript(text, out)
            return None
        if cmd in ("/diff", "/audit"):
            out = cli.tool_git_diff_audit({}, self.workspace)
            self.output("Git diff audit", out)
            self._transcript(text, out)
            return None
        if cmd in ("/secrets", "/scan"):
            self.output("Secret scan", cli.tool_scan_secrets({"path": arg} if arg else {}, self.workspace))
            return None
        if cmd == "/test":
            self.output("Tests", cli.tool_smart_test_runner({"files": arg.split()} if arg else {}, self.workspace))
            return None
        if cmd in cli.MEMORY_SLASH and cli.memory_store():
            self.output("Memory", cli.memory_slash(f"{cmd} {arg}".strip(), self.workspace, self.messages, mode=self.mode))
            return None
        if cmd == "/wiki":
            sub, _, q = arg.partition(" ")
            action = {"lint": "lint", "digest": "digest", "env": "env_list"}.get(sub)
            args = {"action": action} if action else {"action": "search", "query": (q if sub == "search" else arg)}
            if not action and not args["query"]:
                args = {"action": "digest"}
            self.output("Local wiki", cli.tool_local_wiki(args, self.workspace, mode=self.mode))
            return None
        if cmd in ("/save", "/export"):
            full = arg.split(" ", 1)[0].lower() == "full"
            arg = arg.split(" ", 1)[1].strip() if full and " " in arg else ("" if full else arg)
            name, md = self.export(full=full)
            out = Path(arg).expanduser() if arg else self.workspace / name
            out = out if out.is_absolute() else self.workspace / out
            out.write_text(md, encoding="utf-8")
            self.notice(f"Saved {out}")
            return None
        if cmd == "/help":
            self.output("Commands", HELP)
            return None
        self.notice(f"Unknown command {cmd} - /help lists them.", "warn")
        return None

    def export(self, full: bool = False) -> tuple[str, str]:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M")
        if full:
            return f"dl-ai-code-chat-{stamp}-full.md", self.transcript_markdown()
        return (f"dl-ai-code-chat-{stamp}.md",
                cli.format_messages_to_markdown(self.messages, workspace=self.workspace))

    def transcript_events(self) -> list[dict]:
        """This session's transcript since its last /clear, oldest first (newest files are read first, so a long
        history before the /clear is not read)."""
        out: list[dict] = []
        for p in sorted((TRANSCRIPT_DIR / self.name).glob("*.jsonl"), reverse=True):
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "cleared":
                    return out[::-1]
                out.append(ev)
        return out[::-1]

    def transcript_markdown(self) -> str:
        """The chat export with everything the transcript has: every message, thinking block, tool call with its
        result (as the Code tab showed it, up to 4,000 chars) and D.L. CLI notice."""
        model = cli.model_name()
        events = self.transcript_events()
        results = {e.get("id"): e for e in events if e.get("type") == "tool_result"}
        out = ["# Strata CLI Chat Export (full transcript)",
               f"- **Date**: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", f"- **Model**: {model}",
               f"- **Workspace**: `{self.workspace}`", f"- **Events**: {len(events):,}", "", "---", ""]
        who = None
        for ev in events:
            kind = ev.get("type")
            stamp = time.strftime("%H:%M:%S", time.localtime(ev.get("ts") or 0))
            if kind == "user":
                out += [f"## You ({stamp})", "", str(ev.get("text") or ""), ""]
                who = "user"
                continue
            if kind not in ("thinking", "text", "tool_call", "notice"):
                continue
            if who != "model":
                out += [f"## {model} ({stamp})", ""]
                who = "model"
            if kind == "thinking":
                out += ["<details><summary>Thinking</summary>", "", str(ev.get("text") or "").strip(), "",
                        "</details>", ""]
            elif kind == "text":
                out += [str(ev.get("text") or "").strip(), ""]
            elif kind == "notice":
                out += [f"> **D.L. CLI ({stamp}):** {ev.get('text') or ''}", ""]
            else:
                r = results.get(ev.get("id")) or {}
                out += [f"<details><summary>Tool {ev.get('name')} ({stamp})</summary>", "", "````json",
                        json.dumps(ev.get("args"), indent=2, ensure_ascii=False), "````", "", "````",
                        str(r.get("text") or ""), "````", *(["(result cut to 4,000 chars)"] if r.get("truncated") else []),
                        "", "</details>", ""]
        return "\n".join(out)


HELP = """Modes
/plan [task]      Plan Mode: read-only research, ends with "Execute this plan?"
/act [task]       Act Mode (executes the agreed plan when given no task; it is saved as PLAN.md); also /execute
/planfile [path]  The plan the agent is held to (ticks its Progress; done check); off clears it
/yolo             Fully autonomous: nothing asks (sending email included) until you turn it off again
/effort [level]   This session's thinking level: none, low, medium, high, or auto (default; also /effort default)

Tools and jobs
/mcp [on|off N]   On-demand tools: Home Assistant, web search (Exa), Context7, Fetch, DeepL, browser,
                  Proton Mail, Proton Drive, schedule, DeepSeek cloud reasoning, Antigravity
                  (Google Gemini helper), Claude (Anthropic helper), Europe PMC,
                  arXiv preprints, Wikipedia, OSV vulnerabilities, PubChem, IETF RFC, OpenAlex,
                  OpenStreetMap, ClinicalTrials.gov, Open Targets, Reactome, Modern Web, 3D printing
                  (Klipper & Bambu/Prusa filaments), CAD & materials, Game patterns, Croatian & EU laws,
                  live weather, miniature painting & wargaming (3,340+ paints, airbrushing, Warhammer 40k rules/recipes, BGG mechanics),
                  electronics (LCSC/JLCPCB parts, SMD resistor calc, IPC-2152 PCB trace & decoupling), networking & LAN,
                  photography, video & audio (exposure, log profiles, DaVinci Resolve CST, storyboarding, YouTube/Broadcast LUFS, mics),
                  drones & regulations (DJI specs, CCAA & EASA Croatian rules, AMC Portal),
                  Zagreb civic & transit (ZET, BAJS live bikes, 24/7 pharmacies, Poison Control/vet ER, waste, air quality),
                  Croatia live data (HAK roads/borders, DHMZ weather, HNB currency rates, holidays & Sunday shopping, fuel, METAR),
                  SolidCraft 3D CAD (parametric parts, STEP/STL export, GPU rendering into workspace),
                  Ray self-identity & project telemetry (GitHub repo status, commit changelog, host hardware, MCP catalog)
                  (list, turn on/off; they also start when needed)
/schedule ...     Scheduled jobs: /schedule [--email] <when> <task>; list; off|on|run|rm N; stop (the running job)
                  when: 2026-10-16 09:00, tomorrow 07:00, fri 09:00, in 2h, daily 08:00, mon-fri 07:30, every 2h

Workspace
/cd <path>        Change the working directory (project memory follows it)
/diff             Git diff audit (also /audit)   /secrets [path]  Secret scan (also /scan)
/test [files]     Targeted tests                 /memory [search|history|diff|undo|lint]  Memory
/remember [global] <fact>  Save to this project's (or global) memory   /recall <words>  Search memory
!<command>        Run a shell command in the workspace

Session
/status /health   Engine status (also /model), hardware health (also /sys)
/continue         Go on after the agent stopped at its tool-round limit (DL_MAX_TURNS)
/save [file]      Save the chat as Markdown in the workspace (also /export)
/save full [file] The same with the whole run since /clear from the transcript, thinking included
/handoff [p]      Write a handoff brief and reload a clean session (with p, run it next)
/clear            Start a new conversation; the current one is saved (also /new, /reset)
                  A prompt 10 minutes after the last turn starts one by itself (DL_NEW_CHAT_IDLE_S)
/sessions [words] Saved conversations, newest first; words search their titles and messages
/resume N         Bring saved conversation N back (the current one is saved first)
/rename [N] <t>   Name this conversation, or saved conversation N   /delete N  Remove N from the list
/prompts          This conversation's prompts, numbered
/queue [rm|clear] Messages queued while Ray is working; /queue rm N or /queue clear removes them
/edit N <prompt>  Replace prompt N and run it again (what came after it is removed)
/rewind N         Go back to just before prompt N (it and what followed are removed)
/branch N [p]     Keep the whole conversation in /sessions, go on from before prompt N (with p, run it)
/help             This list

Direct lookups, without the model: /exa <query> (also /search), /context7 <library> (also /docs)"""


def schedule_command(arg: str, workspace: Path, yolo: bool = False) -> str:
    """/schedule: the user typed it, so adding a prompt job needs no approval card."""
    sub, _, rest = arg.strip().partition(" ")
    rest = rest.strip()
    if sub in ("", "list", "ls"):
        running = RUNNING.get("job")
        return dl_schedule.list_text() + (f"\nRunning now: job #{running} (/schedule stop)" if running else "")
    if sub == "stop":
        sess = RUNNING.get("session")
        if not sess:
            return "No scheduled job is running."
        sess.cancel.set()                    # stops its model stream and any approval card it waits on
        return f"Stopping job #{RUNNING.get('job')}."
    if sub in ("off", "on", "run", "rm", "remove", "delete") and rest.lstrip("#").isdigit():
        n = int(rest.lstrip("#"))
        if sub in ("rm", "remove", "delete"):
            return f"Removed #{n}." if dl_schedule.remove(n) else f"No job #{n}."
        if sub == "run":
            with dl_schedule._lock:
                data = dl_schedule.load()
                job = next((j for j in data["jobs"] if isinstance(j, dict) and j.get("id") == n), None)
                if not job:
                    return f"No job #{n}."
                job.update(enabled=True, next=time.time())
                if job["spec"]["kind"] == "once":
                    job["spec"]["at"] = time.time()
                    job["spec"].pop("planned", None)       # a run by hand is not late
                dl_schedule.save(data)
            return f"#{n} runs within {dl_schedule.settings()['tick_s']} s."
        job = dl_schedule.set_enabled(n, sub == "on")
        return dl_schedule.summary(job) if job else f"No job #{n}."
    email = "--email" in arg.split()
    text = " ".join(w for w in arg.split() if w != "--email")
    try:
        job = dl_schedule.add(text, workspace=str(workspace), email_result=email, yolo=yolo)
    except dl_schedule.WhenError as e:
        return f"{e}\nUsage: /schedule [--email] <when> <task> · /schedule list · /schedule off|on|run|rm N"
    return f"Scheduled {dl_schedule.summary(job)}"


def add_late_note(args: dict, planned: float, sent: float) -> dict:
    """A line at the top of a scheduled email that went out late, in the email's own language (DeepL detects it
    and translates the English note; English when DeepL is not reachable)."""
    out = dict(args)
    if out.get("html_file") and not out.get("html"):
        try:
            import dl_proton
            out["html"] = dl_proton._html_of(out)       # the note goes into the HTML itself
            out.pop("html_file")
        except Exception:  # noqa: BLE001 - send_mail reports a missing file itself
            pass
    minutes = round((sent - planned) / 60)
    note = (f"Planned for {dl_schedule.hm(planned)}, sent at {dl_schedule.hm(sent)} "
            f"({minutes} min later than planned).")
    sample = (str(out.get("body") or "") or re.sub(r"<[^>]+>", " ", str(out.get("html") or ""))
              or str(out.get("subject") or ""))
    try:
        import dl_translate
        lang = dl_translate.detect(sample)
        if lang and not lang.upper().startswith("EN"):
            note = dl_translate.translate(note, lang)[0] or note
    except Exception:  # noqa: BLE001 - the note stays English
        pass
    if out.get("body"):
        out["body"] = f"{note}\n\n{out['body']}"
    if out.get("html"):
        import dl_proton
        out["html"] = dl_proton.insert_html(str(out["html"]), f"<p><i>{note}</i></p>")
    if not out.get("body") and not out.get("html"):
        out["body"] = note
    return out


# the prompt job running now ({"job": id, "session": Session}), so /schedule stop can interrupt it
RUNNING: dict = {}


# tools a job may use without "acting": a job that only read is run again after the server dropped it
READ_ONLY_TOOLS = {"view_file", "exa_web_search", "resolve_library_id", "get_library_docs", "syntax_guard", "mcp",
                   "switch_workspace"}


class JobRunner:
    """What dl_schedule.Scheduler needs from the daemon: run a job, check and warm the server, report."""

    def __init__(self, registry: "Registry"):
        self.registry = registry

    def main(self) -> Session:
        return self.registry.get(DEFAULT_SESSION)

    def post(self, title: str, text: str, level: str = "info") -> None:
        main = self.main()
        main.output(f"⏰ {title}", text)
        if level == "warn":
            main.notice(f"⏰ {title}", "warn")
        try:
            main.save()
        except Exception:  # noqa: BLE001 - the user's turn may be changing the history right now; its own save follows
            pass

    def notify(self, subject: str, body: str) -> None:
        to = str(dl_schedule.settings().get("notify_email") or "")
        if not to:
            return
        try:
            import dl_proton
            proton = dl_mcp.load_catalog()[0].get("proton")
            sender = (proton.fixed_args.get("from_address") if proton else "") or ""
            out = dl_proton.call("send_mail", {"to": to, "subject": subject, "body": body, "from_address": sender})
        except Exception as e:  # noqa: BLE001
            out = f"Error: {e}"
        if out.startswith("Error"):
            self.main().notice(f"⏰ could not email the notice: {out}", "warn")

    def health(self) -> bool:
        try:
            with cli.urllib.request.urlopen(f"{cli.DEFAULT_URL}/health", timeout=10) as r:
                return json.loads(r.read() or b"{}").get("status") == "ok"
        except Exception:  # noqa: BLE001
            return False

    def warm(self) -> None:
        req = cli.urllib.request.Request(f"{cli.DEFAULT_URL}/v1/load", data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": f"Bearer {cli.DEFAULT_API_KEY}"})
        try:
            cli.urllib.request.urlopen(req, timeout=600).read()
        except Exception:  # noqa: BLE001 - busy means it is loaded; a failure shows when the job runs
            pass

    def run_action(self, job: dict) -> dict:
        """The exact action the user approved when scheduling it: no model, no second card."""
        tool, args = str(job["action"].get("tool")), dict(job["action"].get("args") or {})
        main = self.main()
        ws = Path(job.get("workspace") or main.workspace)
        ws = ws if ws.is_dir() else main.workspace
        reg = dl_mcp.McpRegistry(surface="code")
        dl_mcp.CALL.ctx = {"workspace": ws, "yolo": True, "request_time": time.time(), "registry": reg}
        if tool.endswith("send_mail") and float(job.get("late_s") or 0) > 120:
            args = add_late_note(args, float(job["planned_at"]), time.time())
        try:
            if "__" in tool:
                server = tool.split("__", 1)[0]
                out = reg.enable(server, f"scheduled job #{job['id']}")
                if out.startswith("error"):
                    return {"ok": False, "text": out}
            out = cli.dispatch_dl_tool(tool, args, ws, mode="act",
                                       session_context={"yolo": True, "approve": lambda *a: True, "mcp": reg})
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "text": f"{type(e).__name__}: {e}"}
        finally:
            reg.close()
        return {"ok": not str(out).lower().startswith(("error", "denied")), "text": str(out)}

    def run_prompt(self, job: dict) -> dict:
        """The agent in a session of its own; what it decides by itself asks on the Code tab's card."""
        main = self.main()
        ws = Path(job.get("workspace") or main.workspace)
        s = Session("dl-ai-schedule", ws if ws.is_dir() else main.workspace)
        s.effort = None                                # scheduled jobs keep effort None (the server's shared settings)
        calls: list[str] = []
        asked = []
        own_emit = s.emit

        def emit(ev: dict) -> None:
            if ev.get("type") == "tool_call":
                calls.append(str(ev.get("name")))
            own_emit(ev)

        def approve(kind: str, summary: str, reason: str) -> bool:
            if not asked:
                asked.append(1)
                self.notify(f"Ray: job #{job['id']} waits for your approval",
                            f"The scheduled job #{job['id']} wants to:\n\n{summary}\n\n({reason})\n\n"
                            "Answer it on the Code tab; it counts as a no after 30 minutes.")
            return main.approve(kind, f"[scheduled job #{job['id']}] {summary}", reason, cancel=s.cancel)

        s.emit, s.approve = emit, approve
        s.job_id = job["id"]                           # a job cannot schedule jobs (dl_schedule refuses it)
        s.yolo = bool(job.get("yolo"))                 # scheduled while YOLO was on: runs without asking too
        late = float(job.get("late_s") or 0)
        late_note = (f" It was planned for {dl_schedule.fmt(job['planned_at'])} and runs {late / 60:.0f} min late: "
                     "say so in any email you send." if late > 120 else "")
        prompt = (f"[Scheduled job #{job['id']} ({dl_schedule.describe(job['spec'])}).{late_note} Nobody is "
                  f"watching: do the task and end with the answer.]\n\n{job['prompt']}")

        def acted() -> bool:
            for name in calls:
                if name in READ_ONLY_TOOLS:
                    continue
                route = s.mcp.routes.get(name)
                if route and s.mcp._allowed_in("plan", *route):
                    continue
                return True
            return False
        RUNNING.update(job=job["id"], session=s)
        try:
            s._agent(prompt)
            if s.cancel.is_set():
                return {"ok": False, "text": "stopped with /schedule stop", "acted": acted(), "server_error": False}
            last = next((m for m in reversed(s.messages) if m.get("role") == "assistant" and m.get("content")), {})
            return {"ok": True, "text": plain(last.get("content") or ""), "acted": acted(), "server_error": False}
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            return {"ok": False, "text": msg, "acted": acted(),
                    "server_error": msg.startswith(("Strata API HTTP 5", "Connection failed to Strata"))}
        finally:
            RUNNING.clear()
            s.mcp.close()


class Registry:
    def __init__(self, default_ws: Path):
        self.default_ws = default_ws
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()

    def resume_cut_turns(self) -> list[str]:
        """At start: sessions whose turn was cut off by a kill (a marker left behind) get one resume each."""
        done = []
        for f in sorted(RUN_DIR.glob("*.json")) if RUN_DIR.is_dir() else []:
            try:
                info = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                f.unlink(missing_ok=True)
                continue
            f.unlink(missing_ok=True)
            if info.get("resumed") or time.time() - float(info.get("ts") or 0) > RESUME_MAX_AGE_S:
                continue
            name = str(info.get("session") or f.stem)
            try:
                s = self.get(name)
                cut = str(info.get("text") or "").strip()
                if cut and not any(cut in str(m.get("content") or "") for m in s.messages if m.get("role") == "user"):
                    s._cut_text = cut
                s.resume_later("The session daemon was stopped mid-turn (likely out of RAM)")
                done.append(name)
            except Exception:  # noqa: BLE001 - a session that cannot load is not resumed
                continue
        return done

    def get(self, name: str | None) -> Session:
        name = name or DEFAULT_SESSION
        if not NAME_OK.match(name):
            raise ValueError("bad session name")
        with self.lock:
            if name not in self.sessions:
                self.sessions[name] = Session.load(name, self.default_ws)
            return self.sessions[name]


class Handler(socketserver.StreamRequestHandler):
    registry: Registry

    def send(self, obj: dict) -> None:
        self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        self.wfile.flush()

    def handle(self) -> None:
        attached: tuple[Session, queue.Queue] | None = None
        client_id = uuid.uuid4().hex[:8]
        try:
            for raw in self.rfile:
                try:
                    msg = json.loads(raw)
                    sess = self.registry.get(msg.get("session"))
                except (ValueError, TypeError) as e:
                    self.send({"type": "error", "text": f"bad request: {e}"})
                    continue
                op = msg.get("op")
                if op == "attach" and attached is None:
                    q: queue.Queue = queue.Queue()
                    with sess.lock:
                        sess.clients.add(q)
                        hello = {"type": "hello", "client": client_id, "state": sess.state(),
                                 "events": list(sess.events)}
                    attached = (sess, q)
                    self.send(hello)
                    threading.Thread(target=self._pump, args=(q,), daemon=True).start()
                    continue
                reply: dict = {"type": "ok"}
                if op == "input":
                    raw_text = str(msg.get("text", ""))
                    if raw_text.startswith("/queue_delete "):
                        removed = sess.queue_remove(raw_text.partition(" ")[2])
                        reply = ({"type": "error", "text": "no such queued message"} if removed is None
                                 else {"type": "ok", "item": removed})
                    else:
                        if msg.get("device") in ("phone", "pc", "remote"):   # the server tells (serve/server.py _device)
                            sess.devices[msg.get("origin") or client_id] = msg["device"]
                        res = sess.submit(raw_text, origin=msg.get("origin") or client_id,
                                          effort=msg.get("effort") if msg.get("effort") in EFFORTS else None,
                                          voice=msg.get("voice") is True)
                        if isinstance(res, dict):
                            reply = {"type": "ok", **res}
                elif op in ("approve", "deny"):
                    if not sess.answer(str(msg.get("id", "")), op == "approve"):
                        reply = {"type": "error", "text": "no such approval (already answered?)"}
                elif op == "interrupt":
                    sess.interrupt(promote_id=str(msg.get("id") or ""))
                elif op in ("queue_delete", "queue_remove"):
                    removed = sess.queue_remove(str(msg.get("id") or ""))
                    if removed is None:
                        reply = {"type": "error", "text": "no such queued message"}
                    else:
                        reply = {"type": "ok", "item": removed}
                elif op == "export":
                    name, md = sess.export()
                    reply = {"type": "export", "filename": name, "markdown": md}
                elif op == "state":
                    reply = sess.state()
                elif op == "archives":
                    reply = {"type": "archives", "items": archive_list(sess.name, str(msg.get("query") or "")),
                             "current": {"title": sess.title or sess.auto_title(), "id": sess.archive_id}}
                elif op == "archive_rename":
                    if not archive_rename(sess.name, str(msg.get("id") or ""), str(msg.get("title") or "")):
                        reply = {"type": "error", "text": "no such saved conversation, or no title"}
                    else:
                        sess.emit_state()
                elif op == "archive_delete":
                    if not archive_take(sess.name, str(msg.get("id") or ""), deleted=True):
                        reply = {"type": "error", "text": "no such saved conversation"}
                    else:
                        sess.emit_state()
                else:
                    reply = {"type": "error", "text": f"unknown op {op!r}"}
                if attached is None:
                    self.send(reply)
                    return
                if reply["type"] == "error":
                    attached[1].put(reply)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if attached:
                sess, q = attached
                with sess.lock:
                    sess.clients.discard(q)
                q.put(None)

    def _pump(self, q: queue.Queue) -> None:
        try:
            while True:
                ev = q.get()
                if ev is None:
                    return
                self.send(ev)
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            return


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main() -> int:
    import argparse
    os.environ.setdefault("DL_CHECKPOINTS", "1")             # workspace checkpoints (cli.Checkpoints)
    os.environ.setdefault("DL_TRANSCRIPT", "1")              # every event to TRANSCRIPT_DIR
    ap = argparse.ArgumentParser(description="Ray shared CLI session daemon")
    ap.add_argument("--workspace", default=os.environ.get("STRATA_WORKSPACE_DIR") or os.getcwd())
    ap.add_argument("--socket", default=str(SOCKET_PATH))
    a = ap.parse_args()
    sock = Path(a.socket)
    sock.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(sock.parent, 0o700)
    try:                                   # a stale socket from a crash; a live daemon still answers it
        probe = socket.socket(socket.AF_UNIX)
        probe.connect(str(sock))
        probe.close()
        print(f"[dl-sessiond] already running on {sock}", file=sys.stderr)
        return 1
    except OSError:
        sock.unlink(missing_ok=True)
    Handler.registry = Registry(Path(a.workspace).expanduser().resolve())

    def _stop(*_):                         # systemd's SIGTERM: save the sessions and remove the socket
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _stop)
    old = os.umask(0o177)
    srv = Server(str(sock), Handler)
    os.umask(old)
    print(f"[dl-sessiond] listening on {sock} (workspace {Handler.registry.default_ws})", flush=True)
    resumed = Handler.registry.resume_cut_turns()
    if resumed:
        print(f"[dl-sessiond] resuming the cut-off turn of: {', '.join(resumed)}", flush=True)
    def deepseek_health():                 # the DeepSeek helper's --check: at start, then every 6 h (sooner while failing)
        time.sleep(5)
        fails = 0
        while True:
            ok = True
            try:
                if cli.dl_advisor is not None and cli.dl_profile.env("DL_ADVISOR", "0") == "1":
                    entry = dl_mcp.load_catalog()[0].get("deepseek")
                    res = cli.dl_advisor.health_check(entry.cfg if entry else None)
                    ok = res["ok"]
                    print(f"[dl-sessiond] DeepSeek helper check: {'ok' if ok else 'FAILED'}: {res['line']}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[dl-sessiond] DeepSeek helper check did not run: {e}", flush=True)
            fails = 0 if ok else fails + 1
            time.sleep(cli.dl_advisor.recheck_after(ok, fails) if cli.dl_advisor is not None else 6 * 3600)
    threading.Thread(target=deepseek_health, daemon=True, name="deepseek-health").start()
    runner = JobRunner(Handler.registry)
    sched = dl_schedule.Scheduler(runner.run_prompt, runner.run_action, runner.health, runner.warm, runner.post,
                                  runner.notify)
    sched.start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        sched.stop.set()
        for s in Handler.registry.sessions.values():
            s._clear_running()               # a deliberate stop (SIGTERM) is not a cut-off turn to resume
            try:
                s.save()
            except OSError:
                pass
            s.mcp.close()                    # no browser or Google process outlives the daemon
        sock.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
