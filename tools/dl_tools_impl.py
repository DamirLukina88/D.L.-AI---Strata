"""The core tools: files, commands, web search, library docs, and the MCP built-ins registered at import.

Moved out of dl_cli.py without changes; see dl_cli.py for the entry point and the names tests patch."""
from __future__ import annotations

from pathlib import Path
import difflib
import json
import os
import shutil
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time
import urllib.request
try:
    from . import dl_files
except ImportError:
    import dl_files
try:
    from .dl_boundary import _listeners
except ImportError:
    from dl_boundary import _listeners
try:
    from .dl_common import (
    DEFAULT_CLIENT_IP_KEY,
    DEFAULT_CONTEXT7_KEY,
    DEFAULT_EXA_KEY,
    dl_mcp,
    dl_memory,
    memory_store,
    scan_secrets_in_text,
    validate_syntax,
)
except ImportError:
    from dl_common import (
    DEFAULT_CLIENT_IP_KEY,
    DEFAULT_CONTEXT7_KEY,
    DEFAULT_EXA_KEY,
    dl_mcp,
    dl_memory,
    memory_store,
    scan_secrets_in_text,
    validate_syntax,
)
try:
    from .dl_context import STAND_IN
except ImportError:
    from dl_context import STAND_IN
try:
    from .dl_media import IMAGE_EXTENSIONS
except ImportError:
    from dl_media import IMAGE_EXTENSIONS
try:
    from .dl_prompt import build_dl_system_prompt
except ImportError:
    from dl_prompt import build_dl_system_prompt
try:
    from .dl_status import sync_current_chat_state
except ImportError:
    from dl_status import sync_current_chat_state
try:
    from .dl_tools_schema import DL_TOOLS, resolve_wiki_root
except ImportError:
    from dl_tools_schema import DL_TOOLS, resolve_wiki_root


# Tool implementations
def tool_view_file(args: dict, workspace: Path) -> str:
    path_str = args.get("AbsolutePath") or args.get("path")
    if not path_str:
        return "Error: AbsolutePath required"
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = (workspace / p).resolve()
    if not p.is_file():
        return f"Error: File not found: {p}"
    # an image is shown to the model as an image (tool_result_images), not read as text (that gave raw JPEG bytes)
    if p.suffix.lower() in IMAGE_EXTENSIONS:
        # only an image inside the workspace (or the server's workspace root) is attached (dl_media's
        # tool_result_images); one elsewhere was "shown to you" in words only, and the model described a picture
        # it never saw
        roots = [Path(workspace).resolve()] + ([Path(os.environ["STRATA_WORKSPACE_DIR"]).expanduser().resolve()]
                                               if os.environ.get("STRATA_WORKSPACE_DIR") else [])
        rp = p.resolve()
        if not any(rp == r or r in rp.parents for r in roots):
            return (f"Image file {p} ({p.stat().st_size // 1024} KB) is outside the workspace, so it is not shown to "
                    "you. Copy it into the workspace (run_command cp) and view that copy.")
        return f"Image file {p} ({p.stat().st_size // 1024} KB): shown to you as an image. [[image: {p}]]"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        start = args.get("StartLine", 1) or 1
        end = args.get("EndLine", len(lines)) or len(lines)
        start = max(1, min(start, len(lines)))
        end = max(start, min(end, len(lines)))
        selected = lines[start - 1 : end]
        numbered = [f"{i}: {line}" for i, line in enumerate(selected, start=start)]
        return f"File: {p} (lines {start}-{end} of {len(lines)})\n" + "\n".join(numbered)
    except Exception as e:
        return f"Error reading file {p}: {e}"


def tool_switch_workspace(args: dict, workspace: Path, session_context: dict | None = None) -> str:
    path_str = str(args.get("path") or args.get("workspace") or "").strip()
    if not path_str:
        return "Error: path required"
    new_path = Path(path_str).expanduser()
    if not new_path.is_absolute():
        new_path = (workspace / new_path).resolve()
    else:
        new_path = new_path.resolve()

    if not new_path.exists():
        try:
            new_path.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return f"Error creating target directory {new_path}: {e}"

    if not new_path.is_dir():
        return f"Error: Path {new_path} is not a directory"

    try:
        os.chdir(new_path)
    except Exception as e:
        return f"Error changing working directory to {new_path}: {e}"

    # Update session context state if provided
    wroot = resolve_wiki_root(new_path)
    if session_context is not None:
        session_context["workspace"] = new_path
        messages = session_context.get("messages")
        mode = session_context.get("mode", "act")
        if messages and len(messages) > 0 and messages[0].get("role") == "system":
            messages[0]["content"] = build_dl_system_prompt(new_path, mode=mode)
        sync_current_chat_state(messages, new_path)

    store = memory_store()
    if store:
        wiki_status = f"Memory: project `{dl_memory.resolve_project_slug(new_path, store)}` in {store} (global rules apply too)"
    else:
        wiki_status = f"Local Wiki active ({wroot})" if wroot else "Local Wiki inactive (call local_wiki(action='init') to initialize in this directory)"
    return f"Working directory successfully switched to: {new_path}\n{wiki_status}"


def stand_in_error(new_text: str, old_text: str, what: str) -> str:
    """An error when new_text holds more trim stand-ins (STAND_IN) than the file had: the model copied one out of
    its trimmed history (CONTRA, 2026-10-20: 33 times in 6 h; twice it overwrote a 14k test file with one). A file
    that already holds stand-ins can still be edited, and an edit that replaces one with real text is a repair."""
    added = len(STAND_IN.findall(new_text)) - len(STAND_IN.findall(old_text))
    if added <= 0:
        return ""
    return (f"Error [stand_in_guard]: {what} blocked: the new text holds {added} trim stand-in(s) like "
            f"\"{STAND_IN.search(new_text).group(0)[:60]}...\". D.L. CLI puts that line where it trimmed old text "
            "out of the conversation; it is not file content. view_file the file (or the source you are copying "
            "from) and send the real text.")


_LINE_NUMBER = re.compile(r"^\s*\d+:\s?")
_CURLY = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
NEAREST_FILE_MAX = 2_000_000           # characters of a file the closest lines are looked for in
NEAREST_LINES = 40                     # lines of the target compared, and the most lines shown
NEAREST_CHARS = 4000                   # the most text shown


def _squash(line: str) -> str:
    """A line as the search compares it: no view_file number, no spacing, straight quotes."""
    return re.sub(r"\s+", "", _LINE_NUMBER.sub("", line).translate(_CURLY))


def _weight(squashed: str) -> float:
    return 1.0 if len(squashed) >= 4 else 0.1 if squashed else 0.0        # "}" stands everywhere and proves little


def _closest_window(want: list[str], flat: list[str], skip: set[int]) -> tuple[int, float]:
    """(first line, score) of the place in flat that holds the most lines of want; lines in skip do not count."""
    where: dict[str, list[int]] = {}
    for i, line in enumerate(flat):
        if line and i not in skip:
            where.setdefault(line, []).append(i)
    scores: dict[int, float] = {}
    for k, line in enumerate(want):
        if not line:
            continue
        hits = where.get(line, [])
        if not hits and len(line) >= 8 and k in (0, len(want) - 1):       # a target may start or end inside a line
            hits = [i for i, f in enumerate(flat) if i not in skip and line in f]
        for i in hits:
            scores[i - k] = scores.get(i - k, 0.0) + _weight(line)
    if not scores:
        return -1, 0.0
    best = max(scores, key=lambda i: (scores[i], -i))
    return max(best, 0), scores[best]


def nearest_lines(text: str, target: str, replacement: str) -> str:
    """What a failed replace_file_content says after "not found": the change is already in the file, or the closest
    current lines.  Upstream's strata-edit-recovery (`nearest`, v0.2.46) does the same for its agent; the search for a
    single line remembered slightly wrong is this fork's.  About 60 of 1,090 saved edits (2026-12-30) had failed with
    the path alone."""
    look = "\nview_file it and copy the exact lines to change."
    if len(text) > NEAREST_FILE_MAX:
        return look
    text, target, replacement = (t.replace("\r\n", "\n") for t in (text, target, replacement))
    lines, want = text.splitlines(), [_squash(line) for line in target.splitlines()]
    while want and not want[0]:
        want.pop(0)
    while want and not want[-1]:
        want.pop()
    if not want or not lines:
        return look
    flat = [_squash(line) for line in lines]
    there = set(flat)

    done, taken = "", set()
    stays = {_squash(line) for line in replacement.splitlines()}
    gone = [line for line in want if len(line) >= 4 and line not in stays]
    if len(replacement.strip()) >= 8 and replacement in text and not any(line in there for line in gone):
        at = text.index(replacement)
        first = len(text[:at].splitlines()) + (1 if at == 0 or text[at - 1] == "\n" else 0)
        taken = set(range(first - 1, first + len(replacement.splitlines())))
        done = (f"\nReplacementContent is already in the file, at line {first}: if that is the place you meant, the "
                "change is made; do not send it again.")

    want = want[:NEAREST_LINES]
    best, score = _closest_window(want, flat, taken)
    if done and score * 2 <= sum(map(_weight, want)):
        return done
    if score < 1:                                       # no line of it as written: its longest line, slightly different
        k = max(range(len(want)), key=lambda i: len(want[i]))
        near = difflib.get_close_matches(want[k], [f for f in there if 8 <= len(f) <= 2000], n=1, cutoff=0.6)
        if not near:
            return done or "\nNothing similar is in the file; view_file it and copy the exact lines to change."
        best = max(flat.index(near[0]) - k, 0)

    shown, size = [], 0
    for i in range(best, min(best + len(want), len(lines))):
        line = f"{i + 1}: {lines[i]}"
        size += len(line) + 1
        if size > NEAREST_CHARS:
            break
        shown.append(line)
    excerpt = "\n".join(shown)
    if not shown or not scan_secrets_in_text(excerpt)[0]:
        return done or look
    return (done + "\nThe closest current lines, numbered as in view_file:\n" + excerpt
            + "\nCopy TargetContent exactly from the current lines, without the numbers"
            + (" (view_file shows the rest)." if len(shown) < len(target.strip("\n").splitlines()) else "."))


def tool_write_to_file(args: dict, workspace: Path) -> str:
    path_str = args.get("TargetFile") or args.get("path")
    if not path_str:
        return "Error: TargetFile required"
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = (workspace / p).resolve()
    overwrite = args.get("Overwrite", True)
    if p.exists() and not overwrite:
        return f"Error: File {p} already exists and Overwrite is False"
    content = args.get("CodeContent") or args.get("content") or ""

    try:
        old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
    except OSError:
        old = ""
    err = stand_in_error(content, old, "Write")
    if err:
        return err

    # Pre-write Guardrail 1: scan_secrets
    is_clean, sec_err = scan_secrets_in_text(content, p)
    if not is_clean:
        return f"SECURITY ERROR [scan_secrets]: Write blocked to prevent secret leak:\n{sec_err}\nPlease remove or redact credentials/tokens before writing."

    # Pre-write Guardrail 2: syntax_guard
    is_valid, syn_err = validate_syntax(content, p)
    if not is_valid:
        return f"SYNTAX ERROR [syntax_guard]: Write blocked due to invalid syntax:\n{syn_err}\nPlease fix the syntax error and try again."

    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Successfully wrote {len(content)} characters to {p}"
    except Exception as e:
        return f"Error writing file {p}: {e}"


def tool_replace_file_content(args: dict, workspace: Path) -> str:
    path_str = args.get("TargetFile") or args.get("path")
    if not path_str:
        return "Error: TargetFile required"
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = (workspace / p).resolve()
    if not p.is_file():
        return f"Error: File not found: {p}"
    target = str(args.get("TargetContent") or "")
    replacement = str(args.get("ReplacementContent") or "")
    if not target:                      # "" is in every text: the replacement went to the top of the file
        return "Error: TargetContent is empty; copy the exact lines to change from view_file"
    try:
        # the file's own bytes: a universal-newline read and write turned a CRLF file into LF, and errors="replace"
        # wrote U+FFFD over every byte that was not UTF-8
        try:
            orig = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            return (f"Error: {p} is not UTF-8 text; replace_file_content would change its other bytes. "
                    "Edit it with run_command (sed, python) instead.")
        if "\r\n" in orig:                             # the model writes \n; the file's lines end in \r\n
            if target not in orig:
                target = target.replace("\r\n", "\n").replace("\n", "\r\n")
            # always, also when the target matched as written: "one" -> "one\nhalf" left a bare \n among \r\n
            replacement = replacement.replace("\r\n", "\n").replace("\n", "\r\n")
        if target not in orig:
            if STAND_IN.search(target):
                return (f"Error: TargetContent not found in {p}: it holds a trim stand-in "
                        f"(\"{STAND_IN.search(target).group(0)[:60]}...\"), not the file's text. view_file the "
                        "lines you want to change and copy them exactly.")
            return (f"Error: TargetContent not found in {p}"
                    + nearest_lines(orig, str(args.get("TargetContent")), str(args.get("ReplacementContent") or "")))
        new_text = orig.replace(target, replacement, 1)
        err = stand_in_error(new_text, orig, "File modification")
        if err:
            return err

        # Pre-write Guardrail 1: scan_secrets
        is_clean, sec_err = scan_secrets_in_text(new_text, p)
        if not is_clean:
            return f"SECURITY ERROR [scan_secrets]: File modification blocked to prevent secret leak:\n{sec_err}\nPlease remove or redact credentials/tokens before saving."

        # Pre-write Guardrail 2: syntax_guard
        is_valid, syn_err = validate_syntax(new_text, p)
        if not is_valid:
            return f"SYNTAX ERROR [syntax_guard]: File modification blocked due to invalid syntax:\n{syn_err}\nPlease fix the syntax error and try again."

        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        return f"Successfully updated {p}"
    except Exception as e:
        return f"Error updating file {p}: {e}"


RUN_COMMAND_TIMEOUT_S = 120.0


# a command that leaves something running (dl_boundary.DETACHES, kept here without the import): that child keeps
# the output file and writes on after the call, so it gets a named log on disk (an unlinked file in /tmp, a tmpfs
# here, filled RAM that nothing could see or read)
_LEAVES_RUNNING = re.compile(r"(?<![&>|])&(?![&>\d])|\bnohup\b|\bsetsid\b|\bdisown\b")
RUN_LOG_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "dl-ai" / "run-logs"
RUN_OUTPUT_READ_MAX = 4 << 20          # bytes read back per stream (the result is capped far below that anyway)


RUN_LOG_KEEP_S = 7 * 86400


def _prune_run_logs() -> None:
    """Logs of commands left running, after a week: nothing else ever removes them."""
    cutoff = time.time() - RUN_LOG_KEEP_S
    for f in RUN_LOG_DIR.glob("cmd-*"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def _read_back(f) -> str:
    f.seek(0)
    data = f.read(RUN_OUTPUT_READ_MAX + 1)
    more = len(data) > RUN_OUTPUT_READ_MAX
    return data[:RUN_OUTPUT_READ_MAX].decode("utf-8", errors="replace") + ("\n[... output cut at 4 MB ...]" if more else "")


# ------------------------------------------------------------------ manage_files (tools/dl_files.py)

def _file_roots(workspace: Path) -> list[Path]:
    """The session workspace and the server workspace (the Server Workspace page's folder)."""
    roots = [Path(workspace).resolve()]
    env = os.environ.get("STRATA_WORKSPACE_DIR")
    if env:
        r = Path(env).expanduser().resolve()
        if r not in roots:
            roots.append(r)
    return roots


def _in_roots(path_str, workspace: Path, roots: list[Path]) -> tuple[Path, str]:
    """(root, path relative to it); the deepest root that holds the path wins (one may be inside the other)."""
    raw = str(path_str if path_str is not None else "").strip()
    p = Path(raw).expanduser()
    p = p if p.is_absolute() else Path(workspace) / p
    p = p.parent.resolve() / p.name if p.name not in ("", ".", "..") else p.resolve()
    for root in sorted(roots, key=lambda r: len(r.parts), reverse=True):
        if p == root or p.is_relative_to(root):
            return root, "" if p == root else p.relative_to(root).as_posix()
    raise dl_files.FileOpError(f"{p} is outside the workspace ({roots[0]})"
                               + (f" and the server workspace ({roots[1]})" if len(roots) > 1 else "")
                               + ": manage_files works only there (run_command asks the user for anything else)")


def _show(root: Path, rel: str, workspace: Path) -> str:
    full = root / rel if rel else root
    try:
        return full.relative_to(Path(workspace).resolve()).as_posix() or "."
    except ValueError:
        return str(full)


def _by_root(paths, workspace, roots) -> dict:
    groups: dict[Path, list[str]] = {}
    for ps in paths:
        root, rel = _in_roots(ps, workspace, roots)
        groups.setdefault(root, []).append(rel)
    return groups


def _merge(total: dict, r: dict, root: Path, workspace: Path, ids: bool = False, to_root: Path | None = None):
    show = lambda rel: _show(root, rel, workspace)  # noqa: E731
    to = lambda rel: _show(to_root or root, rel, workspace)  # noqa: E731
    for d in r.get("done", []):
        if "from" in d:
            total["done"].append(f"{show(d['from']) if ':' not in d['from'] else d['from']} -> {to(d['to'])}")
        elif ids and "id" in d:
            total["done"].append(f"{show(d['path'])} (trash id {d['id']})")
        else:
            total["done"].append(show(d.get("path", "")))
    total["skipped"] += [f"{show(x['path']) if x.get('path') else ''}: {x['reason']}" for x in r.get("skipped", [])]
    total["errors"] += [x["error"] for x in r.get("errors", [])]
    total["trashed"] += [f"{t} ({to_root or root})" for t in r.get("trashed", [])]


def tool_manage_files(args: dict, workspace: Path) -> str:
    action = str(args.get("action") or "").strip().lower()
    paths = args.get("paths")
    if isinstance(paths, str):
        paths = [paths]
    paths = [str(x) for x in (paths or []) if str(x).strip()]
    on_conflict = str(args.get("on_conflict") or "keep_both").strip().lower()
    if on_conflict not in dl_files.ACTIONS:
        return "Error: on_conflict must be keep_both, replace or skip"
    roots = _file_roots(workspace)
    total = {"done": [], "skipped": [], "errors": [], "trashed": []}
    try:
        if action == "list_trash":
            lines = []
            for root in roots:
                for it in dl_files.list_trash(root):
                    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(it["deleted"]))
                    lines.append(f"- {it['id']}: {_show(root, it['path'], workspace)}{'/' if it['is_dir'] else ''} "
                                 f"({it['size']} bytes, deleted {when})")
            return ("Trash (restore with action=restore, paths=[ids]; kept for "
                    f"{dl_files.TRASH_DAYS} days):\n" + "\n".join(lines)) if lines else "The trash is empty."
        if action not in ("trash", "restore", "move", "copy", "rename", "batch_rename", "mkdir", "zip", "unzip"):
            return ("Error: action must be one of trash, restore, list_trash, move, copy, rename, batch_rename, "
                    "mkdir, zip, unzip")
        if not paths:
            return f"Error: {action} needs paths"
        verb = {"trash": "Moved to the trash", "restore": "Restored", "move": "Moved", "copy": "Copied",
                "rename": "Renamed", "batch_rename": "Renamed", "mkdir": "Made", "zip": "Zipped",
                "unzip": "Unpacked"}[action]
        if action == "restore":
            found = set()
            for root in roots:
                mine = [x for x in paths if x in {it["id"] for it in dl_files.list_trash(root)}]
                found.update(mine)
                if mine:
                    _merge(total, dl_files.restore(root, mine, default=on_conflict), root, workspace)
            missing = [x for x in paths if x not in found]
            if missing:
                total["errors"].append(f"not in the trash: {', '.join(missing)} (action=list_trash shows the ids)")
        elif action == "trash":
            for root, rels in _by_root(paths, workspace, roots).items():
                _merge(total, dl_files.trash(root, rels), root, workspace, ids=True)
        elif action in ("move", "copy"):
            dest = args.get("destination")
            if dest is None or not str(dest).strip():
                return f"Error: {action} needs destination (a folder)"
            dest_root, dest_rel = _in_roots(dest, workspace, roots)
            op = dl_files.move if action == "move" else dl_files.copy
            for root, rels in _by_root(paths, workspace, roots).items():
                _merge(total, op(root, rels, dest_rel, default=on_conflict, dest_root=dest_root), root, workspace,
                       to_root=dest_root)
        elif action == "rename":
            if len(paths) != 1 or not str(args.get("new_name") or "").strip():
                return "Error: rename takes one path and new_name (several at once: action=batch_rename)"
            root, rel = _in_roots(paths[0], workspace, roots)
            _merge(total, dl_files.rename(root, rel, args.get("new_name"), default=on_conflict), root, workspace)
        elif action == "batch_rename":
            start = args.get("start", 1)
            for root, rels in _by_root(paths, workspace, roots).items():
                _merge(total, dl_files.batch_rename(
                    root, rels, find=args.get("find"), replace=str(args.get("replace") or ""),
                    regex=bool(args.get("regex")), pattern=args.get("pattern"),
                    start=int(start) if str(start).lstrip("-").isdigit() else 1, preview=False,
                    default=on_conflict), root, workspace)
        elif action == "mkdir":
            for ps in paths:
                root, rel = _in_roots(ps, workspace, roots)
                _merge(total, dl_files.mkdir(root, rel), root, workspace)
        elif action == "unzip":
            root, rel = _in_roots(paths[0], workspace, roots)
            dest = args.get("destination")
            dest_rel = None
            if dest is not None and str(dest).strip():
                droot, dest_rel = _in_roots(dest, workspace, roots)
                if droot != root:
                    return "Error: unzip into the same workspace as the archive, then move the result"
            _merge(total, dl_files.unzip(root, rel, dest_rel, default=on_conflict), root, workspace)
        elif action == "zip":
            groups = _by_root(paths, workspace, roots)
            if len(groups) != 1:
                return "Error: zip items from one workspace at a time"
            root, rels = next(iter(groups.items()))
            out_dir = Path(tempfile.mkdtemp(prefix=".ray-zip-", dir=root))
            try:
                made, name = dl_files.zip_paths(root, rels, out_dir=out_dir)
                dest = args.get("destination")
                if dest is not None and str(dest).strip():
                    troot, trel = _in_roots(dest, workspace, roots)
                    target = troot / trel
                    if target.is_dir():
                        target = target / name
                else:
                    first = dl_files.resolve(root, rels[0])
                    troot, target = root, first.parent / name
                if not target.name.lower().endswith(".zip"):
                    target = target.with_name(target.name + ".zip")
                dl_files.resolve(troot, dl_files.relpath(troot, target))       # inside, not .trash
                if target.exists():
                    if on_conflict == "skip":
                        total["skipped"].append(f"{_show(troot, dl_files.relpath(troot, target), workspace)}: "
                                                "already exists")
                    elif on_conflict == "replace":
                        total["trashed"] += [f"{t} ({troot})" for t in
                                             dl_files.trash(troot, [dl_files.relpath(troot, target)])["trashed"]]
                    else:
                        target = dl_files.free_name(target, False)
                if not total["skipped"]:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(made), str(target))
                    total["done"].append(f"{_show(troot, dl_files.relpath(troot, target), workspace)} "
                                         f"({target.stat().st_size} bytes)")
            finally:
                shutil.rmtree(out_dir, ignore_errors=True)
    except dl_files.FileOpError as e:
        return f"Error: {e}"
    except OSError as e:
        return f"Error: {e.strerror or e}"
    out = []
    if total["done"]:
        out.append(f"{verb} {len(total['done'])}:\n" + "\n".join(f"- {d}" for d in total["done"]))
    if total["skipped"]:
        out.append("Skipped:\n" + "\n".join(f"- {d}" for d in total["skipped"]))
    if total["errors"]:
        out.append("Errors:\n" + "\n".join(f"- {d}" for d in total["errors"]))
    if total["trashed"] and action != "trash":          # what a replace moved aside (a trash lists its own ids)
        out.append("Replaced items are in the trash (restorable with action=restore): " + ", ".join(total["trashed"]))
    return "\n".join(out) if out else "Nothing to do."


def tool_run_command(args: dict, workspace: Path, interactive: bool = False) -> str:
    """interactive: the user's own `!cmd` in the terminal REPL - it keeps the terminal (sudo's password prompt, ssh)
    instead of running in a session of its own with no stdin."""
    cmd = args.get("CommandLine") or args.get("command")
    if not cmd:
        return "Error: CommandLine required"
    cwd_str = args.get("Cwd")
    # relative to the workspace (as the approval gate reads it), not to this process's folder
    cwd = (workspace / Path(str(cwd_str)).expanduser()).resolve() if cwd_str else workspace
    # Output goes to files, not pipes: a child left running in the background (`server &` without a redirect)
    # kept a pipe open, so the call waited the whole timeout and returned no output.  Its own session, so a
    # timeout ends the whole group (`a && b`, pipelines), not only the shell; what was printed is kept.
    log_note = ""
    try:
        if _LEAVES_RUNNING.search(str(cmd)):
            RUN_LOG_DIR.mkdir(parents=True, exist_ok=True)
            _prune_run_logs()
            # a name of its own (two in one second from the daemon's sessions emptied each other's log)
            prefix = time.strftime("cmd-%Y%m%d-%H%M%S-")
            fd, out_path = tempfile.mkstemp(dir=RUN_LOG_DIR, prefix=prefix, suffix=".out")
            fo = os.fdopen(fd, "w+b")
            fe = open(out_path[:-4] + ".err", "w+b")
            log_paths = (out_path, fe.name)
            log_note = f"\n[What it left running writes on to {log_paths[0]} and {log_paths[1]}]"
        else:
            fo, fe = tempfile.TemporaryFile(), tempfile.TemporaryFile()
        with fo, fe:
            proc = subprocess.Popen(str(cmd), shell=True, cwd=cwd, stdin=None if interactive else subprocess.DEVNULL,
                                    stdout=fo, stderr=fe, start_new_session=not interactive)
            try:
                code = proc.wait(timeout=RUN_COMMAND_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                if interactive:             # in the REPL's own group: its children by name, then the shell
                    try:
                        import psutil
                        for c in psutil.Process(proc.pid).children(recursive=True):
                            try:
                                c.kill()
                            except psutil.Error:
                                pass
                    except Exception:
                        pass
                try:
                    # the group only when it has its own: in the REPL's group (interactive) there is no group
                    # proc.pid, killpg found nothing and the wait below never ended
                    os.killpg(proc.pid, signal.SIGKILL) if hasattr(os, "killpg") and not interactive else proc.kill()
                except OSError:
                    proc.kill()
                proc.wait()
                code = None
            stdout, stderr = _read_back(fo), _read_back(fe)
        out = []
        if stdout:
            out.append(stdout)
        if stderr:
            out.append(f"Stderr:\n{stderr}")
        out.append(f"[Command exited with code {code}]" if code is not None
                   else f"Error: Command timed out after {RUN_COMMAND_TIMEOUT_S:.0f}s (ended; its output so far is above)")
        return "\n".join(out).strip() + log_note
    except Exception as e:
        return f"Error running command: {e}"


def _note_new_listeners(bg: list, before: dict, t0: float, wait_s: float = 1.5) -> None:
    """Adds to bg the ports that processes started since t0 began listening on (a server needs a moment to bind)."""
    import psutil
    end = time.time() + wait_s
    while True:
        new = {k: v for k, v in _listeners().items()
               if k not in before and v >= t0 - 1 and k[0] not in (os.getpid(), os.getppid())}
        if new or time.time() >= end:
            break
        time.sleep(0.25)
    known = {(p, port) for p, port, _, _ in bg}
    for (pid, port), started in new.items():
        if (pid, port) in known:
            continue
        try:
            name = psutil.Process(pid).name()
        except psutil.Error:
            name = "background"
        bg.append((pid, port, started, name))


def tool_exa_web_search(args: dict) -> str:
    query = args.get("query")
    if not query:
        return "Error: query required"
    try:
        num_results = max(1, min(int(args.get("num_results", 5) or 5), 10))
    except (TypeError, ValueError):     # "five" or a list from the model
        num_results = 5
    api_key = DEFAULT_EXA_KEY
    if not api_key:
        return "Error: EXA_API_KEY is not set (add it to ~/.config/dl-ai/secrets.env)"
    url = "https://api.exa.ai/search"
    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json"
    }
    payload = {
        "query": query,
        "numResults": num_results,
        "useAutoprompt": True,
        "contents": {
            "text": {"maxCharacters": 800}
        }
    }
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = data.get("results") or []
            if not results:
                return f"No search results found for: '{query}'"
            out = [f"Exa Web Search results for: '{query}'\n"]
            for i, r in enumerate(results, 1):
                title = r.get("title") or "Untitled"
                link = r.get("url") or ""
                text = (r.get("text") or "").strip()
                out.append(f"[{i}] {title}\nURL: {link}\nSummary: {text}\n")
            return "\n".join(out)
    except Exception as e:
        return f"Error searching Exa: {e}"


CONTEXT7_TIMEOUT_S = 60.0
CONTEXT7_CMD = ["/usr/bin/npx", "@upstash/context7-mcp@1.0.31"]


def call_context7_mcp_raw(tool_name: str, arguments: dict) -> str:
    proc = None
    env = {
        **{k: os.environ[k] for k in ("HOME", "USER", "LANG", "TMPDIR", "XDG_CACHE_HOME") if k in os.environ},
        "CONTEXT7_API_KEY": DEFAULT_CONTEXT7_KEY,
        "CLIENT_IP_ENCRYPTION_KEY": DEFAULT_CLIENT_IP_KEY,
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:" + os.environ.get("PATH", "")
    }
    try:
        proc = subprocess.Popen(
            CONTEXT7_CMD,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,      # never read: a chatty server filled the pipe and stopped
            text=True,
            env=env
        )
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "dl-cli", "version": "1.0"}
            }
        }
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()

        call_req = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments
            }
        }
        proc.stdin.write(json.dumps(call_req) + "\n")
        proc.stdin.flush()

        # the answer is read on a thread with a deadline: a server that hangs held the whole turn, and the process
        # was only terminated (never waited for: a zombie), and not at all when something raised
        lines: queue.Queue = queue.Queue()

        def pump():
            for x in proc.stdout:
                lines.put(x)
            lines.put(None)
        threading.Thread(target=pump, daemon=True).start()
        result_text, deadline = "", time.monotonic() + CONTEXT7_TIMEOUT_S
        while True:
            try:
                line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return f"Error calling Context7 MCP: no answer in {CONTEXT7_TIMEOUT_S:.0f} s"
            if line is None:
                break
            try:
                res = json.loads(line)
            except ValueError:
                continue
            if isinstance(res, dict) and res.get("id") == 2:
                content_items = (res.get("result") or {}).get("content") or []
                texts = [item.get("text", "") for item in content_items if item.get("type") == "text"]
                result_text = "\n".join(texts)
                break
        return result_text.strip() or "No documentation content returned by Context7."
    except Exception as e:
        return f"Error calling Context7 MCP: {e}"
    finally:
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass


def tool_context7_resolve(args: dict) -> str:
    lib = args.get("libraryName")
    if not lib:
        return "Error: libraryName required"
    return call_context7_mcp_raw("resolve-library-id", {"libraryName": lib})


def tool_context7_docs(args: dict) -> str:
    lib_id = args.get("context7CompatibleLibraryID")
    if not lib_id:
        return "Error: context7CompatibleLibraryID required"
    payload = {"context7CompatibleLibraryID": lib_id}
    if args.get("topic"):
        payload["topic"] = args["topic"]
    if args.get("mode"):
        payload["mode"] = args["mode"]
    return call_context7_mcp_raw("get-library-docs", payload)


if dl_mcp is not None:
    # mcp.json can load Exa on demand ({"builtin": "exa"}) instead of offering it with every turn
    _exa = next(t for t in DL_TOOLS if t["function"]["name"] == "exa_web_search")["function"]
    dl_mcp.register_builtin("exa", [{"name": "web_search", "description": _exa["description"],
                                     "inputSchema": _exa["parameters"]}],
                            lambda tool, args: tool_exa_web_search(args))
    # Proton Mail through the local Proton Mail Bridge ({"builtin": "proton"}), standard library only
    try:
        try:
            from tools import dl_proton
        except ImportError:
            import dl_proton
        dl_mcp.register_builtin("proton", dl_proton.TOOLS, dl_proton.call)
    except ImportError:
        pass
    # Proton Drive through Proton's own proton-drive program ({"builtin": "protondrive"}), standard library only
    try:
        try:
            from tools import dl_proton_drive
        except ImportError:
            import dl_proton_drive
        dl_mcp.register_builtin("protondrive", dl_proton_drive.TOOLS, dl_proton_drive.call)
    except ImportError:
        pass
    try:
        try:
            from tools import dl_antigravity
        except ImportError:
            import dl_antigravity
        dl_mcp.register_builtin("antigravity", dl_antigravity.TOOLS, dl_antigravity.call)
    except ImportError:
        pass
    try:
        try:
            from tools import dl_claude
        except ImportError:
            import dl_claude
        dl_mcp.register_builtin("claude", dl_claude.TOOLS, dl_claude.call)
    except ImportError:
        pass
    # DeepL for whole texts, HTML and files ({"builtin": "deepl"}), standard library only
    try:
        try:
            from tools import dl_translate
        except ImportError:
            import dl_translate
        dl_mcp.register_builtin("deepl", dl_translate.TOOLS, dl_translate.call)
    except ImportError:
        pass
    # scheduled jobs ({"builtin": "schedule"}); the session daemon runs them
    try:
        try:
            from tools import dl_schedule
        except ImportError:
            import dl_schedule
        dl_mcp.register_builtin("schedule", dl_schedule.TOOLS, dl_schedule.call)
    except ImportError:
        pass
