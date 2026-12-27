"""Ray's file manager routes for the Server Workspace page: trash and restore, move, copy, duplicate, rename, batch
rename, new folder, unzip, and a zip of a selection to download.  The work is done by tools/dl_files.py, which Ray's
manage_files tool shares.  Fork-only (upstream has no such routes); server.py calls handle_get / handle_post.

Every POST takes JSON from Strata's own page only (`_own_page`, as /api/workspace/delete).  A clash with an existing
name is answered with the list of clashes and nothing changed, unless the request settles it (see dl_files).
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from serve.late import server as _server

try:
    import dl_files                  # tools/ is on sys.path (server.py)
except ImportError:
    from tools import dl_files

ZIP_DIR = ".ray-zips"            # in the workspace, so a big zip is written to its disk and not to a RAM /tmp
ZIP_KEEP_S = 15 * 60             # a zip nobody fetched is removed after this long
MAX_ITEMS = 10000
_MUSIC_INTERNAL_DIRS = (".staging", ".ray-zips")


def music_dir() -> Path:
    """The file manager's Music root: $MUSIC_DIR, else ~/Music (read at call time, so a test can point it elsewhere).
    It was the music downloader's folder (serve/ray_music.py, removed 2026-12-27); the file manager keeps it."""
    return Path(os.environ.get("MUSIC_DIR") or (Path.home() / "Music")).expanduser().resolve()


def resolve_root(name: str | None = None) -> tuple[str, Path]:
    """Resolve an allowed file-manager root: 'workspace' (default) or 'music' (~/Music)."""
    if name is not None and not isinstance(name, str):
        raise dl_files.FileOpError("root must be a string")
    key = (name or "").strip().lower()
    if key in ("", "workspace"):
        root = _server().WORKSPACE_DIR.resolve()
        root.mkdir(parents=True, exist_ok=True)
        return "workspace", root
    if key == "music":
        root = music_dir()
        root.mkdir(parents=True, exist_ok=True)
        return "music", root
    raise dl_files.FileOpError(f"unknown root: {name!r}")


def safe_root_path(root: Path, rel_path: str, *, allow_hidden: bool = False) -> Path | None:
    """Resolve `rel_path` strictly inside `root` (blocks traversal, NUL, and hidden segments by default)."""
    if not rel_path or "\x00" in rel_path:
        return None
    try:
        root_r = Path(root).resolve()
        clean = str(rel_path).replace("\\", "/").lstrip("/")
        if not clean:
            return None
        target = (root_r / clean).resolve()
        rel = target.relative_to(root_r)
        if target == root_r:
            return None
        if not allow_hidden and any(part.startswith(".") for part in rel.parts):
            return None
        return target
    except (ValueError, OSError):
        return None


def _reject_music_internal(req: dict) -> None:
    """Block file ops targeting internal music staging/zip directories."""
    vals: list[str] = []
    for k in ("path", "dest"):
        v = req.get(k)
        if isinstance(v, str) and v:
            vals.append(v)
    paths = req.get("paths")
    if isinstance(paths, list):
        vals.extend(p for p in paths if isinstance(p, str))
    for raw in vals:
        parts = [p for p in raw.replace("\\", "/").strip().strip("/").split("/") if p not in ("", ".")]
        if parts and parts[0] in _MUSIC_INTERNAL_DIRS:
            raise dl_files.FileOpError(f"{raw}: internal directory cannot be changed")


def _paths(req, key="paths") -> list[str]:
    v = req.get(key)
    if not isinstance(v, list) or not all(isinstance(p, str) for p in v):
        raise dl_files.FileOpError(f"{key} must be a list of paths")
    if len(v) > MAX_ITEMS:
        raise dl_files.FileOpError(f"at most {MAX_ITEMS} items at once")
    return v


def _str(req, key, required=True) -> str | None:
    v = req.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str):
        raise dl_files.FileOpError(f"{key} must be a string")
    return v


def _settling(req) -> dict:
    decisions = req.get("decisions") or {}
    if not isinstance(decisions, dict):
        raise dl_files.FileOpError("decisions must map a path to replace, keep_both or skip")
    default = req.get("on_conflict") or "ask"
    if not isinstance(default, str):
        raise dl_files.FileOpError("on_conflict must be a string")
    return {"decisions": decisions, "default": default}


def _empty(root, req):
    if req.get("all") is True:
        return dl_files.empty_trash(root)
    return dl_files.empty_trash(root, _paths(req, "ids"))


def _batch(root, req):
    start = req.get("start", 1)
    if isinstance(start, bool) or not isinstance(start, int):
        raise dl_files.FileOpError("start must be a whole number")
    return dl_files.batch_rename(root, _paths(req), find=_str(req, "find", False), replace=_str(req, "replace", False)
                                 or "", regex=bool(req.get("regex")), pattern=_str(req, "pattern", False),
                                 start=start, preview=req.get("preview", True) is not False, **_settling(req))


def _zip_ticket(root, req):
    sweep_zips(root)
    out_dir = root / ZIP_DIR / secrets.token_hex(8)
    out_dir.mkdir(parents=True)
    try:
        out, name = dl_files.zip_paths(root, _paths(req), out_dir=out_dir)
    except BaseException:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    ticket = _server().new_download_ticket(out, ttl=ZIP_KEEP_S)
    return {"url": f"api/workspace/download?ticket={ticket}", "name": name, "size": out.stat().st_size}


POST_ROUTES = {
    "/api/workspace/trash": lambda root, req: dl_files.trash(root, _paths(req)),
    "/api/workspace/restore": lambda root, req: dl_files.restore(root, _paths(req, "ids"), **_settling(req)),
    "/api/workspace/trash/empty": _empty,
    "/api/workspace/move": lambda root, req: dl_files.move(root, _paths(req), _str(req, "dest"), **_settling(req)),
    "/api/workspace/copy": lambda root, req: dl_files.copy(root, _paths(req), _str(req, "dest"), **_settling(req)),
    "/api/workspace/duplicate": lambda root, req: dl_files.duplicate(root, _paths(req)),
    "/api/workspace/rename": lambda root, req: dl_files.rename(root, _str(req, "path"), _str(req, "name"),
                                                               **_settling(req)),
    "/api/workspace/batch-rename": _batch,
    "/api/workspace/mkdir": lambda root, req: dl_files.mkdir(root, _str(req, "path")),
    "/api/workspace/unzip": lambda root, req: dl_files.unzip(root, _str(req, "path"), _str(req, "dest", False),
                                                             **_settling(req)),
    "/api/workspace/zip-ticket": _zip_ticket,
}


def _root() -> Path:
    return resolve_root("workspace")[1]


def handle_post(h, path: str) -> bool:
    """True when `path` is one of these routes (answered, whatever the outcome)."""
    op = POST_ROUTES.get(path)
    if op is None:
        return False
    if not h._own_page("workspace files can be changed"):
        return True
    try:
        req = json.loads(h._body() or b"{}")
    except ValueError:
        req = None
    if not isinstance(req, dict):
        h._json(400, {"error": {"message": "send a JSON object"}})
        return True
    try:
        root_name, root = resolve_root(req.get("root"))
        if root_name == "music":
            _reject_music_internal(req)
        h._json(200, op(root, req))
    except dl_files.FileOpError as e:
        h._json(400, {"error": {"message": str(e)}})
    except OSError as e:
        h._json(500, {"error": {"message": f"{path.rsplit('/', 1)[-1]} failed: {e.strerror or e}"}})
    return True


def handle_get(h, path: str) -> bool:
    if path != "/api/workspace/trash":
        return False
    if not h._authorized():
        return True
    qs = parse_qs(urlsplit(h.path).query)
    root_arg = (qs.get("root") or [""])[0]
    try:
        _, root = resolve_root(root_arg)
        h._json(200, {"items": dl_files.list_trash(root), "days": dl_files.TRASH_DAYS})
    except dl_files.FileOpError as e:
        h._json(400, {"error": {"message": str(e)}})
    except OSError as e:
        h._json(500, {"error": {"message": f"failed to list the trash: {e.strerror or e}"}})
    return True


def sweep_zips(root: Path, now: float | None = None):
    """Remove the download zips older than ZIP_KEEP_S (their tickets have expired)."""
    now = time.time() if now is None else now
    d = root / ZIP_DIR
    if not d.is_dir():
        return
    for sub in d.iterdir():
        try:
            if now - sub.stat().st_mtime > ZIP_KEEP_S:
                shutil.rmtree(sub, ignore_errors=True)
        except OSError:
            pass


def after_download(target: Path):
    """A ticket's file was sent: a zip made for it goes now (the ticket was single-use)."""
    try:
        resolved = target.resolve()
        zip_roots = {
            _server().WORKSPACE_DIR.resolve() / ZIP_DIR,
            music_dir() / ZIP_DIR,
        }
        if resolved.parent.parent in zip_roots:
            shutil.rmtree(resolved.parent, ignore_errors=True)
    except (OSError, ValueError):
        pass
