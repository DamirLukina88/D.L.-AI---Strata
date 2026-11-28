"""Workspace file operations: trash, restore, move, copy, rename, batch rename, new folder, zip and unzip.

Shared by the Server Workspace page (serve/ray_files.py) and Ray's manage_files tool (dl_tools_impl.py).  Every
function works inside a root folder, on paths relative to it ("a/b.txt"); nothing reaches outside the root, through
"..", an absolute path or a symlink.

Deleting moves an item to root/.trash/<id>/ (its meta.json keeps where it was), so it can be restored; entries older
than TRASH_DAYS go when the trash is next listed.  .trash/.gitignore holds "*", so a git project used as a workspace
does not show it.

A name clash (the target exists) is settled per target by `decisions` {target: "replace" | "keep_both" | "skip"},
else by `default`.  With default "ask" an undecided clash changes nothing at all: the result lists the clashes, and
the caller asks and sends the operation again with the answers.  "replace" moves the existing item to the trash
first, so it too can be undone; "keep_both" gives the new one a free name ("report (2).pdf").

Every operation returns {"done": [...], "skipped": [...], "conflicts": [...], "errors": [...], "trashed": [...]}:
one item that fails does not stop the others.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import string
import tempfile
import time
import zipfile
from pathlib import Path

TRASH = ".trash"
TRASH_DAYS = 30
ACTIONS = ("replace", "keep_both", "skip")
DEFAULTS = ACTIONS + ("ask",)
# an archive may unpack to this much whatever its ratio; above it, to at most UNZIP_RATIO times its own size
UNZIP_FREE_BYTES = 1 << 30
UNZIP_RATIO = 20
# compressing these again only costs time
_STORED_EXTS = {".zip", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".jpg", ".jpeg", ".png", ".gif",
                ".webp", ".heic", ".avif", ".mp3", ".m4a", ".ogg", ".opus", ".flac", ".mp4", ".mkv", ".webm",
                ".mov", ".apk", ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".epub"}
_DOUBLE_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")


class FileOpError(ValueError):
    """A path or argument this module refuses; its text is meant for the user."""


# ------------------------------------------------------------------ paths

def resolve(root: Path, rel, *, allow_root: bool = False) -> Path:
    """`rel` inside `root` as a path whose last part is not followed (a symlink is moved or trashed as itself).
    Refused: the root itself (unless allow_root), "..", anything under .trash, and anything that lands outside."""
    root = Path(root).resolve()
    clean = str(rel if rel is not None else "").replace("\\", "/").strip().strip("/")
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if not parts:
        if allow_root:
            return root
        raise FileOpError("the workspace folder itself cannot be changed")
    if ".." in parts:
        raise FileOpError(f"{clean}: '..' is not allowed in a path")
    if "\x00" in clean:
        raise FileOpError("a path cannot hold a NUL character")
    if parts[0] == TRASH:
        raise FileOpError(f"{clean}: the trash is changed only through restore and empty trash")
    parent = (root.joinpath(*parts[:-1])).resolve()
    if parent != root and not parent.is_relative_to(root):
        raise FileOpError(f"{clean}: outside the workspace")
    p = parent / parts[-1]
    if parent == root and parts[-1] == TRASH:
        raise FileOpError(f"{clean}: the trash is changed only through restore and empty trash")
    if p.is_symlink():
        try:
            target = p.resolve()
        except OSError:
            target = None
        if target is None or not (target == root or target.is_relative_to(root)):
            raise FileOpError(f"{clean}: a link that points outside the workspace")
    return p


def relpath(root: Path, p: Path) -> str:
    root = Path(root).resolve()
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return (p.parent.resolve() / p.name).relative_to(root).as_posix()


def check_name(name) -> str:
    """A single file or folder name: no slash, not "." or "..", not empty, at most 255 bytes."""
    name = str(name if name is not None else "").strip()
    if not name or name in (".", ".."):
        raise FileOpError("a name cannot be empty, '.' or '..'")
    if "/" in name or "\\" in name or "\x00" in name:
        raise FileOpError(f"{name}: a name cannot hold '/', '\\' or NUL")
    if len(name.encode("utf-8", "surrogateescape")) > 255:
        raise FileOpError(f"{name[:40]}...: a name is at most 255 bytes")
    if name == TRASH:
        raise FileOpError(f"{TRASH} is the trash's own name")
    return name


def _exists(p: Path) -> bool:
    return p.exists() or p.is_symlink()


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _split_name(name: str, is_dir: bool) -> tuple[str, str]:
    if is_dir:
        return name, ""
    low = name.lower()
    for ext in _DOUBLE_EXTS:
        if low.endswith(ext) and len(name) > len(ext):
            return name[:-len(ext)], name[-len(ext):]
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        return name, ""
    return stem, "." + ext


def free_name(dest: Path, is_dir: bool | None = None, taken=()) -> Path:
    """The first of "name (2).ext", "name (3).ext"... that does not exist (nor is in `taken`)."""
    is_dir = dest.is_dir() if is_dir is None else is_dir
    stem, ext = _split_name(dest.name, is_dir)
    m = re.fullmatch(r"(.*) \((\d+)\)", stem)
    base, n = (m.group(1), int(m.group(2)) + 1) if m else (stem, 2)
    taken = set(taken)
    while True:
        cand = dest.with_name(f"{base} ({n}){ext}")
        if not _exists(cand) and cand not in taken:
            return cand
        n += 1


def _size(p: Path) -> int:
    if p.is_symlink() or not p.is_dir():
        try:
            return p.lstat().st_size
        except OSError:
            return 0
    total = 0
    for dirpath, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def _result() -> dict:
    return {"done": [], "skipped": [], "conflicts": [], "errors": [], "trashed": []}


def _check_default(default: str) -> str:
    if default not in DEFAULTS:
        raise FileOpError(f"on_conflict must be one of {', '.join(DEFAULTS)}")
    return default


def _remove(p: Path):
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        p.unlink()


def _pick(root: Path, paths, res) -> list[Path]:
    """The selected items that exist, each once and outermost only (a selected folder takes what is inside it)."""
    found: dict[Path, str] = {}
    for rel in paths:
        try:
            p = resolve(root, rel)
            if not _exists(p):
                raise FileOpError(f"{rel}: not found")
            found.setdefault(p, str(rel))
        except FileOpError as e:
            res["errors"].append({"path": str(rel), "error": str(e)})
    out = []
    for p in found:
        if any(q != p and p.is_relative_to(q) for q in found):
            res["skipped"].append({"path": relpath(root, p), "reason": "inside another selected folder"})
        else:
            out.append(p)
    return out


# ------------------------------------------------------------------ trash

def trash_dir(root: Path) -> Path:
    d = Path(root).resolve() / TRASH
    d.mkdir(exist_ok=True)
    gi = d / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n")
    return d


def _trash_one(root: Path, p: Path, now: float | None = None) -> str:
    now = time.time() if now is None else now
    tid = f"{int(now)}-{secrets.token_hex(4)}"
    entry = trash_dir(root) / tid
    entry.mkdir()
    meta = {"id": tid, "path": relpath(root, p), "name": p.name, "is_dir": p.is_dir() and not p.is_symlink(),
            "size": _size(p), "deleted": int(now)}
    (entry / "meta.json").write_text(json.dumps(meta))
    try:
        shutil.move(str(p), str(entry / "item"))
    except BaseException:
        shutil.rmtree(entry, ignore_errors=True)
        raise
    return tid


def trash(root: Path, paths, now: float | None = None) -> dict:
    """Move each path to the trash.  done: [{"path", "id"}]."""
    root = Path(root).resolve()
    res = _result()
    for p in _pick(root, paths, res):
        key = relpath(root, p)
        try:
            tid = _trash_one(root, p, now)
            res["done"].append({"path": key, "id": tid})
            res["trashed"].append(tid)
        except OSError as e:
            res["errors"].append({"path": key, "error": f"{key}: {e.strerror or e}"})
    return res


def _trash_entries(root: Path) -> list[tuple[Path, dict]]:
    d = Path(root).resolve() / TRASH
    out = []
    if not d.is_dir():
        return out
    for entry in d.iterdir():
        if not entry.is_dir() or entry.is_symlink():
            continue
        try:
            meta = json.loads((entry / "meta.json").read_text())
        except (OSError, ValueError):
            meta = None
        if not isinstance(meta, dict) or not _exists(entry / "item"):
            # a half-written entry (a crash between mkdir and the move): nothing to restore
            if not _exists(entry / "item"):
                shutil.rmtree(entry, ignore_errors=True)
            continue
        meta["id"] = entry.name
        out.append((entry, meta))
    return out


def purge_old(root: Path, days: float = TRASH_DAYS, now: float | None = None) -> int:
    now = time.time() if now is None else now
    n = 0
    for entry, meta in _trash_entries(root):
        if now - float(meta.get("deleted") or 0) > days * 86400:
            shutil.rmtree(entry, ignore_errors=True)
            n += 1
    return n


def list_trash(root: Path, now: float | None = None) -> list[dict]:
    """The trash, newest first (entries past TRASH_DAYS are removed first)."""
    purge_old(root, now=now)
    items = [m for _, m in _trash_entries(root)]
    items.sort(key=lambda m: (-int(m.get("deleted") or 0), m.get("path") or ""))
    return items


def _trash_id(tid) -> str:
    tid = str(tid or "")
    if not re.fullmatch(r"\d+-[0-9a-f]{8}", tid):
        raise FileOpError(f"{tid}: not a trash entry")
    return tid


def empty_trash(root: Path, ids=None) -> dict:
    """Delete trash entries for good: the ones named, or all of them."""
    root = Path(root).resolve()
    res = _result()
    entries = {m["id"]: (e, m) for e, m in _trash_entries(root)}
    wanted = list(entries) if ids is None else ids
    for tid in wanted:
        try:
            tid = _trash_id(tid)
            if tid not in entries:
                raise FileOpError(f"{tid}: not in the trash")
            shutil.rmtree(entries[tid][0])
            res["done"].append({"id": tid, "path": entries[tid][1].get("path")})
        except (FileOpError, OSError) as e:
            res["errors"].append({"path": str(tid), "error": str(e)})
    return res


# ------------------------------------------------------------------ the shared clash-settling step

def _settle(jobs, decisions, default, res, root_of_dest):
    """jobs: [(key, src, dest, is_dir)].  Fills res["conflicts"] for clashes the caller has not decided; with any
    left under "ask", returns None (nothing may change).  Otherwise [(key, src, final_dest, replace_existing)]."""
    decisions = {str(k): v for k, v in (decisions or {}).items()}
    for v in decisions.values():
        if v not in ACTIONS:
            raise FileOpError(f"a decision must be one of {', '.join(ACTIONS)}")
    planned = []
    taken: set[Path] = set()
    for key, src, dest, is_dir in jobs:
        clash = (_exists(dest) and not (src is not None and _same(src, dest) and src.name != dest.name)) \
            or dest in taken
        if not clash:
            planned.append((key, src, dest, False))
            taken.add(dest)
            continue
        target_rel = relpath(root_of_dest, dest)
        choice = decisions.get(target_rel) or decisions.get(key) or default
        if choice == "ask":
            res["conflicts"].append({"path": key, "target": target_rel, "is_dir": is_dir,
                                     "existing_is_dir": dest.is_dir()})
            continue
        if choice == "skip":
            res["skipped"].append({"path": key, "reason": f"{target_rel} already exists"})
            continue
        if choice == "keep_both" or dest in taken:
            dest = free_name(dest, is_dir, taken)
            planned.append((key, src, dest, False))
        else:
            planned.append((key, src, dest, True))
        taken.add(dest)
    if res["conflicts"]:
        return None
    return planned


def _make_room(dest: Path, dest_root: Path, res, now=None):
    tid = _trash_one(dest_root, dest, now)
    res["trashed"].append(tid)


# ------------------------------------------------------------------ restore, move, copy, rename, mkdir

def restore(root: Path, ids, decisions=None, default: str = "ask", now: float | None = None) -> dict:
    """Put trash entries back where they were (their folders are made again if needed)."""
    root = Path(root).resolve()
    _check_default(default)
    res = _result()
    entries = {m["id"]: (e, m) for e, m in _trash_entries(root)}
    jobs = []
    for tid in ids:
        try:
            tid = _trash_id(tid)
            if tid not in entries:
                raise FileOpError(f"{tid}: not in the trash")
            entry, meta = entries[tid]
            dest = resolve(root, meta.get("path"))
            jobs.append((tid, entry / "item", dest, bool(meta.get("is_dir"))))
        except FileOpError as e:
            res["errors"].append({"path": str(tid), "error": str(e)})
    planned = _settle(jobs, decisions, default, res, root)
    if planned is None:
        return res
    for tid, src, dest, replace in planned:
        try:
            if replace:
                _make_room(dest, root, res, now)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            shutil.rmtree(entries[tid][0], ignore_errors=True)
            res["done"].append({"id": tid, "path": relpath(root, dest)})
        except OSError as e:
            res["errors"].append({"path": tid, "error": f"{entries[tid][1].get('path')}: {e.strerror or e}"})
    return res


def _transfer(root, paths, dest, decisions, default, dest_root, copy: bool, now=None) -> dict:
    root = Path(root).resolve()
    dest_root = Path(dest_root).resolve() if dest_root is not None else root
    _check_default(default)
    res = _result()
    dest_dir = resolve(dest_root, dest, allow_root=True)
    if not dest_dir.is_dir():
        raise FileOpError(f"{dest or '/'}: not a folder")
    jobs = []
    for src in _pick(root, paths, res):
        key = relpath(root, src)
        try:
            if src.is_dir() and not src.is_symlink() and (dest_dir.resolve() == src.resolve()
                                                          or dest_dir.resolve().is_relative_to(src.resolve())):
                raise FileOpError(f"{key}: a folder cannot go into itself")
            target = dest_dir / src.name
            if not copy and target == src:
                res["skipped"].append({"path": key, "reason": "already there"})
                continue
            jobs.append((key, src, target, src.is_dir() and not src.is_symlink()))
        except FileOpError as e:
            res["errors"].append({"path": key, "error": str(e)})
    planned = _settle(jobs, decisions, default, res, dest_root)
    if planned is None:
        return res
    for key, src, target, replace in planned:
        try:
            if replace:
                if target.resolve() == src.resolve():
                    res["skipped"].append({"path": key, "reason": "it would replace itself"})
                    continue
                _make_room(target, dest_root, res, now)
            if copy:
                if src.is_dir() and not src.is_symlink():
                    shutil.copytree(src, target, symlinks=True)
                elif src.is_symlink():
                    os.symlink(os.readlink(src), target)
                else:
                    shutil.copy2(src, target)
            else:
                shutil.move(str(src), str(target))
            res["done"].append({"from": key, "to": relpath(dest_root, target)})
        except OSError as e:
            res["errors"].append({"path": key, "error": f"{key}: {e.strerror or e}"})
    return res


def move(root: Path, paths, dest, decisions=None, default: str = "ask", dest_root: Path | None = None,
         now: float | None = None) -> dict:
    """Move paths into the folder `dest` ("" = the root), of `dest_root` if given (another workspace)."""
    return _transfer(root, paths, dest, decisions, default, dest_root, copy=False, now=now)


def copy(root: Path, paths, dest, decisions=None, default: str = "ask", dest_root: Path | None = None,
         now: float | None = None) -> dict:
    """Copy paths into the folder `dest`.  Links inside a copied folder stay links."""
    return _transfer(root, paths, dest, decisions, default, dest_root, copy=True, now=now)


def duplicate(root: Path, paths) -> dict:
    """A copy of each path next to it, under a free name ("notes (2).txt")."""
    root = Path(root).resolve()
    res = _result()
    by_parent: dict[str, list] = {}
    for p in _pick(root, paths, res):
        by_parent.setdefault(relpath(root, p.parent) if p.parent != root else "", []).append(relpath(root, p))
    for parent, rels in by_parent.items():
        r = copy(root, rels, parent, default="keep_both")
        for k in res:
            res[k].extend(r[k])
    return res


def rename(root: Path, path, new_name, decisions=None, default: str = "ask", now: float | None = None) -> dict:
    root = Path(root).resolve()
    _check_default(default)
    res = _result()
    src = resolve(root, path)
    if not _exists(src):
        raise FileOpError(f"{path}: not found")
    new_name = check_name(new_name)
    key = relpath(root, src)
    if new_name == src.name:
        res["skipped"].append({"path": key, "reason": "the name is unchanged"})
        return res
    target = src.with_name(new_name)
    planned = _settle([(key, src, target, src.is_dir() and not src.is_symlink())], decisions, default, res, root)
    if planned is None:
        return res
    for key, src, target, replace in planned:
        try:
            if replace:
                _make_room(target, root, res, now)
            src.rename(target)
            res["done"].append({"from": key, "to": relpath(root, target)})
        except OSError as e:
            res["errors"].append({"path": key, "error": f"{key}: {e.strerror or e}"})
    return res


def mkdir(root: Path, path) -> dict:
    root = Path(root).resolve()
    res = _result()
    p = resolve(root, path)
    check_name(p.name)
    if _exists(p):
        raise FileOpError(f"{relpath(root, p)} already exists")
    p.mkdir(parents=True)
    res["done"].append({"path": relpath(root, p)})
    return res


# ------------------------------------------------------------------ batch rename

def _check_pattern(pattern: str):
    try:
        fields = list(string.Formatter().parse(pattern))
    except ValueError as e:
        raise FileOpError(f"pattern: {e}") from None
    for _lit, field, spec, conv in fields:
        if field is None:
            continue
        if field not in ("name", "ext", "n") or conv:
            raise FileOpError(f"pattern: unknown field {{{field}}} (use {{name}}, {{ext}} and {{n}})")
        if spec and field != "n" and not re.fullmatch(r"[<>^]?\d*", spec):
            raise FileOpError(f"pattern: {{{field}:{spec}}} is not allowed")
        if field == "n" and spec and not re.fullmatch(r"0?\d{1,2}d?", spec):
            raise FileOpError(f"pattern: {{n:{spec}}}: use a width like {{n:03}}")


def batch_names(items, *, find=None, replace: str = "", regex: bool = False, pattern=None, start: int = 1) -> list:
    """The new names for `items` [(name, is_dir)], in order: find/replace in the whole name (a regular expression
    if regex), or a pattern with {name} (the name without its extension), {ext} ("" or ".jpg") and {n} (start,
    start+1, ...; {n:03} pads to three digits).  A pattern without {ext} keeps each file's extension."""
    out = []
    if pattern is not None and str(pattern) != "":
        pattern = str(pattern)
        _check_pattern(pattern)
        keep_ext = "{ext" not in pattern
        for i, (name, is_dir) in enumerate(items):
            stem, ext = _split_name(name, is_dir)
            new = pattern.format(name=stem, ext=ext, n=int(start) + i)
            out.append(new + ext if keep_ext else new)
        return out
    if not find:
        raise FileOpError("give find (with replace) or a pattern")
    if regex:
        try:
            rx = re.compile(str(find))
        except re.error as e:
            raise FileOpError(f"find: {e}") from None
        try:
            return [rx.sub(str(replace), name) for name, _ in items]
        except (re.error, IndexError) as e:
            raise FileOpError(f"replace: {e}") from None
    return [name.replace(str(find), str(replace)) for name, _ in items]


def batch_rename(root: Path, paths, *, find=None, replace: str = "", regex: bool = False, pattern=None,
                 start: int = 1, preview: bool = True, decisions=None, default: str = "ask",
                 now: float | None = None) -> dict:
    """Rename several items at once.  preview: only res["preview"] = [{"path", "new_name", "target", "problem"}]
    (problem: None, "unchanged", "invalid: ...", "duplicate" or "exists").  A swap a->b, b->a works, and so does
    renaming a folder together with things inside it."""
    root = Path(root).resolve()
    _check_default(default)
    res = _result()
    srcs: list[Path] = []
    for rel in paths:
        try:
            p = resolve(root, rel)
            if not _exists(p):
                raise FileOpError(f"{rel}: not found")
            if p not in srcs:
                srcs.append(p)
        except FileOpError as e:
            res["errors"].append({"path": str(rel), "error": str(e)})
    names = batch_names([(p.name, p.is_dir() and not p.is_symlink()) for p in srcs], find=find, replace=replace,
                        regex=regex, pattern=pattern, start=start)
    moving = {p for p, n in zip(srcs, names) if n != p.name}
    rows, counts = [], {}
    for p, n in zip(srcs, names):
        # an unchanged item is not a claim on its name: what is renamed onto it clashes with it as "exists"
        if n != p.name and n and "/" not in n and n not in (".", ".."):
            counts[p.with_name(n)] = counts.get(p.with_name(n), 0) + 1
    for p, n in zip(srcs, names):
        row = {"path": relpath(root, p), "new_name": n, "target": None, "problem": None}
        try:
            check_name(n)
            target = p.with_name(n)
            row["target"] = relpath(root, target)
            if n == p.name:
                row["problem"] = "unchanged"
            elif counts.get(target, 0) > 1:
                row["problem"] = "duplicate"
            elif _exists(target) and target not in moving and not (_same(p, target)):
                row["problem"] = "exists"
        except FileOpError as e:
            row["problem"] = f"invalid: {e}"
        rows.append(row)
    res["preview"] = rows
    if preview:
        return res
    jobs = []
    for p, row in zip(srcs, rows):
        prob = row["problem"]
        if prob == "unchanged":
            res["skipped"].append({"path": row["path"], "reason": "the name is unchanged"})
        elif prob and prob != "exists":
            res["errors"].append({"path": row["path"], "error": f"{row['path']}: {prob}"})
        else:
            jobs.append((row["path"], p, p.with_name(row["new_name"]), p.is_dir() and not p.is_symlink(),
                         prob == "exists"))
    # clashes with items outside the batch are settled like any other; the batch's own targets are free by now
    outside = [(k, s, d, isd) for k, s, d, isd, ex in jobs if ex]
    inside = [(k, s, d, False) for k, s, d, isd, ex in jobs if not ex]
    planned_out = _settle(outside, decisions, default, res, root)
    if planned_out is None:
        return res
    planned = inside + planned_out
    # the deepest first, a whole level at a time: renaming a folder would move the paths of what is inside it
    for depth in sorted({len(src.parts) for _k, src, _t, _r in planned}, reverse=True):
        _rename_level(root, [j for j in planned if len(j[1].parts) == depth], res, now)
    return res


def _rename_level(root: Path, planned, res, now=None):
    """Two steps, through temporary names, so a swap a->b, b->a works."""
    temps = []
    for key, src, target, replace in planned:
        tmp = src.with_name(f".ray-rename-{secrets.token_hex(4)}")
        try:
            src.rename(tmp)
            temps.append((key, src, tmp, target, replace))
        except OSError as e:
            res["errors"].append({"path": key, "error": f"{key}: {e.strerror or e}"})
    for key, src, tmp, target, replace in temps:
        try:
            if replace and _exists(target):
                _make_room(target, root, res, now)
            if _exists(target):            # keep_both picked a name that something took meanwhile
                target = free_name(target, tmp.is_dir())
            tmp.rename(target)
            res["done"].append({"from": key, "to": relpath(root, target)})
        except OSError as e:
            try:
                tmp.rename(src)
            except OSError:
                pass
            res["errors"].append({"path": key, "error": f"{key}: {e.strerror or e}"})


# ------------------------------------------------------------------ zip and unzip

def _zip_members(root: Path, paths) -> tuple[list[tuple[Path, str]], str]:
    """(file, name in the archive) for every file under the paths, named from their deepest common folder, and a
    name for the archive."""
    root = Path(root).resolve()
    picked = []
    for rel in paths:
        p = resolve(root, rel)
        if not _exists(p):
            raise FileOpError(f"{rel}: not found")
        if not any(p.is_relative_to(q) for q in picked):
            picked = [q for q in picked if not q.is_relative_to(p)] + [p]
    if not picked:
        raise FileOpError("nothing to zip")
    common = Path(os.path.commonpath([str(p.parent) for p in picked]))
    members = []

    def add(f: Path):
        if f.is_symlink():
            try:
                t = f.resolve()
            except OSError:
                return
            if not t.is_relative_to(root) or not t.is_file():
                return
        if f.is_file():
            members.append((f, f.relative_to(common).as_posix()))

    for p in picked:
        if p.is_dir() and not p.is_symlink():
            for dirpath, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if not (Path(dirpath) / d).is_symlink())
                if not files and not dirs:
                    members.append((Path(dirpath), Path(dirpath).relative_to(common).as_posix() + "/"))
                for f in sorted(files):
                    add(Path(dirpath) / f)
        else:
            add(p)
    if len(picked) == 1:
        name = _split_name(picked[0].name, picked[0].is_dir())[0] + ".zip"
    else:
        name = f"{common.name if common != root else 'workspace'}-{len(picked)}-items.zip"
    return members, name


def zip_paths(root: Path, paths, out_dir: Path | None = None) -> tuple[Path, str]:
    """A zip of the paths (folders with everything in them), written to out_dir (a temp folder if None).
    Returns (the zip file, a name to download it as)."""
    members, name = _zip_members(root, paths)
    out_dir = Path(out_dir) if out_dir is not None else Path(tempfile.mkdtemp(prefix="ray-zip-"))
    out = out_dir / name
    with zipfile.ZipFile(out, "w", allowZip64=True) as zf:
        for f, arc in members:
            if arc.endswith("/"):
                zf.writestr(arc, b"")
                continue
            how = zipfile.ZIP_STORED if f.suffix.lower() in _STORED_EXTS else zipfile.ZIP_DEFLATED
            zf.write(f, arc, compress_type=how)
    return out, name


def _member_parts(info: zipfile.ZipInfo) -> list[str]:
    name = info.filename.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise FileOpError(f"{info.filename}: an absolute path in the archive")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise FileOpError(f"{info.filename}: '..' in the archive")
    if parts and parts[0] == TRASH:
        raise FileOpError(f"{info.filename}: a {TRASH} folder in the archive")
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        raise FileOpError(f"{info.filename}: a link in the archive")
    return parts


def unzip(root: Path, archive, dest=None, decisions=None, default: str = "ask", now: float | None = None) -> dict:
    """Unpack a .zip into the folder `dest` (default: next to it, a folder named like the archive).  Clashes are
    settled per top-level entry of the archive.  Refused whole: an entry outside the folder ("..", an absolute
    path), a link, or an archive that would unpack to more than the free disk space or than UNZIP_RATIO times its
    own size (when that is above UNZIP_FREE_BYTES)."""
    root = Path(root).resolve()
    _check_default(default)
    res = _result()
    src = resolve(root, archive)
    if not src.is_file():
        raise FileOpError(f"{archive}: not found")
    if dest is None or str(dest).strip() == "":
        dest_dir = src.with_name(_split_name(src.name, False)[0])
    else:
        dest_dir = resolve(root, dest, allow_root=True)
    if _exists(dest_dir) and not dest_dir.is_dir():
        raise FileOpError(f"{relpath(root, dest_dir)} is a file, not a folder")
    try:
        zf = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as e:
        raise FileOpError(f"{archive}: not a zip archive ({e})") from None
    with zf:
        infos = zf.infolist()
        tops: dict[str, bool] = {}
        total = 0
        for info in infos:
            parts = _member_parts(info)
            if not parts:
                continue
            if info.flag_bits & 0x1:
                raise FileOpError(f"{archive}: the archive is encrypted")
            total += info.file_size
            is_dir_top = len(parts) > 1 or info.is_dir()
            tops[parts[0]] = tops.get(parts[0], False) or is_dir_top
        own = src.stat().st_size
        if total > UNZIP_FREE_BYTES and total > UNZIP_RATIO * own:
            raise FileOpError(f"{archive}: it would unpack to {total >> 20} MB, {total // max(own, 1)} times its "
                              "size: refused as a possible zip bomb")
        free = shutil.disk_usage(root).free
        if total > free:
            raise FileOpError(f"{archive}: it needs {total >> 20} MB and the disk has {free >> 20} MB free")
        jobs = [(name, None, dest_dir / name, is_dir) for name, is_dir in sorted(tops.items())]
        planned = _settle(jobs, decisions, default, res, root)
        if planned is None:
            return res
        made = not dest_dir.exists()
        dest_dir.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".ray-unzip-", dir=dest_dir))
        try:
            wanted = {key: (target, replace) for key, _s, target, replace in planned}
            for info in infos:
                parts = _member_parts(info)
                if not parts or parts[0] not in wanted:
                    continue
                out = stage.joinpath(*parts)
                if info.is_dir():
                    out.mkdir(parents=True, exist_ok=True)
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as r, open(out, "wb") as w:
                    shutil.copyfileobj(r, w, 1 << 20)
            for key, (target, replace) in wanted.items():
                staged = stage / key
                if not _exists(staged):
                    continue
                if replace:
                    _make_room(target, root, res, now)
                shutil.move(str(staged), str(target))
                res["done"].append({"from": f"{src.name}:{key}", "to": relpath(root, target)})
        except (OSError, zipfile.BadZipFile, RuntimeError) as e:
            res["errors"].append({"path": relpath(root, src), "error": f"{src.name}: {e}"})
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            if made and not any(dest_dir.iterdir()):
                dest_dir.rmdir()
    return res
