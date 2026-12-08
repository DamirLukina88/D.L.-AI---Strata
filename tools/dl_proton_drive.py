"""tools/dl_proton_drive.py - Proton Drive for D.L. CLI through Proton's own `proton-drive` command-line program.

Run in process as the built-in "protondrive" (mcp.json: {"builtin": "protondrive"}).  It runs one `proton-drive ... --json`
command per tool call and turns the answer into short text.  The program keeps its signed-in session in the system's
secret store (libsecret); it is signed in once by the user in a terminal (`proton-drive auth login`, then the browser),
never by the agent: there is no sign-in tool here.  Settings, read fresh on every call:
    PROTON_DRIVE_CLI    the program, default ~/.local/share/dl-ai/proton-drive/proton-drive (Proton's release 0.9.0
                        was checked against the SHA-512 on its download page, 2026-12-08)
Local files (upload sources, the download folder) must be inside the session's workspace.  Drive paths start with
/my-files (the user's files); `list_files` with "/" shows the other roots (/shared-with-me, /trash, ...).  Deleting
for good is not offered: `trash` moves items to Proton Drive's trash, where they can be restored.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

DEFAULT_CLI = Path.home() / ".local" / "share" / "dl-ai" / "proton-drive" / "proton-drive"
TIMEOUT = 120                 # a listing or a change
TRANSFER_TIMEOUT = 900        # an upload or a download
MAX_LIST = 200
NOT_SIGNED_IN = ("Error: Proton Drive is not signed in. Only the user can sign in: in a terminal, "
                 "`{cli} auth login`, then the browser. Do not try to sign in yourself.")

_PATH = {"type": "string", "description": "A Proton Drive path, e.g. /my-files/Documents (the user's files start "
                                          "with /my-files)"}
_PATHS = {"description": "One Proton Drive path or a list of them", "anyOf": [{"type": "string"},
                                                                            {"type": "array", "items": {"type": "string"}}]}
TOOLS = [
    {"name": "list_files", "description": "List a Proton Drive folder: name, type, size, last change. \"/\" lists the "
                                          "roots (/my-files, /shared-with-me, /shared-by-me, /trash, ...).",
     "inputSchema": {"type": "object", "properties": {
         "path": dict(_PATH, description="Folder to list, default /my-files"),
         "type": {"type": "string", "enum": ["file", "folder"], "description": "Only files or only folders"}}}},
    {"name": "file_info", "description": "Details of one Proton Drive file or folder (size, times, sharing).",
     "inputSchema": {"type": "object", "properties": {"path": _PATH}, "required": ["path"]}},
    {"name": "download", "description": "Download Proton Drive files or folders into the workspace. An existing local "
                                        "file of the same name is kept and the download gets a new name.",
     "inputSchema": {"type": "object", "properties": {
         "paths": _PATHS,
         "to": {"type": "string", "description": "Workspace folder to download into, default the workspace itself"}},
         "required": ["paths"]}},
    {"name": "upload", "description": "Upload workspace files or folders to a Proton Drive folder. A file that is "
                                      "already there with other content gets a new name unless `replace_existing`.",
     "inputSchema": {"type": "object", "properties": {
         "files": {"description": "One workspace path or a list of them",
                   "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
         "folder": dict(_PATH, description="Proton Drive folder to upload into, e.g. /my-files/Reports"),
         "replace_existing": {"type": "boolean", "description": "Keep the Drive file and add this upload as its new "
                                                                "version (default false: upload under a new name)"}},
         "required": ["files", "folder"]}},
    {"name": "create_folder", "description": "Create a folder in Proton Drive.",
     "inputSchema": {"type": "object", "properties": {
         "parent": dict(_PATH, description="Folder to create it in, e.g. /my-files"),
         "name": {"type": "string", "description": "The new folder's name"}}, "required": ["parent", "name"]}},
    {"name": "trash", "description": "Move Proton Drive files or folders to Proton Drive's trash (they can be "
                                     "restored; nothing is deleted for good).",
     "inputSchema": {"type": "object", "properties": {"paths": _PATHS}, "required": ["paths"]}},
    {"name": "share_status", "description": "Who a Proton Drive file or folder is shared with.",
     "inputSchema": {"type": "object", "properties": {"path": _PATH}, "required": ["path"]}},
    {"name": "share", "description": "Invite people to a Proton Drive file or folder (Proton sends them an "
                                     "invitation email).",
     "inputSchema": {"type": "object", "properties": {
         "path": _PATH,
         "emails": {"description": "One address or a list", "anyOf": [{"type": "string"},
                                                                     {"type": "array", "items": {"type": "string"}}]},
         "role": {"type": "string", "enum": ["viewer", "editor"], "description": "Default viewer"},
         "message": {"type": "string", "description": "A note in the invitation"}}, "required": ["path", "emails"]}},
]


class DriveError(Exception):
    pass


def cli_path() -> Path:
    return Path(os.path.expanduser(os.environ.get("PROTON_DRIVE_CLI") or str(DEFAULT_CLI)))


def _list(value) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [str(v).strip() for v in items if str(v or "").strip()]


def _drive_path(p: str) -> str:
    p = str(p or "").strip()
    if not p.startswith("/"):
        raise DriveError(f"{p!r} is not a Proton Drive path: they start with /, e.g. /my-files/{p.lstrip('./')}")
    return p


def _workspace() -> Path | None:
    try:
        import dl_mcp
    except ImportError:
        try:
            from tools import dl_mcp
        except ImportError:
            return None
    ws = dl_mcp.call_context().get("workspace")
    return Path(ws).resolve() if ws else None


def _local(p: str, must_exist: bool) -> Path:
    """A local path inside the workspace (relative ones are taken from it)."""
    ws = _workspace()
    f = Path(os.path.expanduser(str(p).strip()))
    if not f.is_absolute():
        f = (ws or Path.cwd()) / f
    f = f.resolve()
    if ws is not None and not f.is_relative_to(ws):
        raise DriveError(f"{p!r} is outside the workspace {ws}")
    if must_exist and not f.exists():
        raise DriveError(f"{p!r} does not exist")
    return f


def run(args: list[str], timeout: float = TIMEOUT) -> str:
    """Runs `proton-drive <args> --json` and returns its standard output (DriveError on failure)."""
    cli = cli_path()
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise DriveError(f"the Proton Drive program is not installed at {cli}")
    env = dict(os.environ, PROTON_DRIVE_LOG_LEVEL=os.environ.get("PROTON_DRIVE_LOG_LEVEL", "WARNING"),
               NO_COLOR="1")
    try:
        r = subprocess.run([str(cli), *args, "--json"], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        raise DriveError(f"Proton Drive did not answer within {int(timeout)} s") from None
    out, err = r.stdout.strip(), r.stderr.strip()
    both = f"{out}\n{err}"
    if "need to login" in both or "missing RefreshToken" in both or "Failed to refresh session" in both:
        raise DriveError(NOT_SIGNED_IN.format(cli=cli)[len("Error: "):])
    if r.returncode != 0:
        raise DriveError((err or out or f"exit code {r.returncode}")[-1500:])
    return out


def _json(text: str):
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _name(node: dict) -> str:
    n = node.get("name")
    if isinstance(n, dict):
        return str(n.get("value") if n.get("ok") else (n.get("error") or {}).get("name") or "(name not readable)")
    return str(n or node.get("path") or "?")


def _size(node: dict) -> str:
    rev = node.get("activeRevision") or {}
    size = rev.get("claimedSize") if isinstance(rev, dict) else None
    if size is None:
        size = node.get("totalStorageSize")
    if size is None:
        return "-"
    size = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "-"


def _line(node: dict) -> str:
    if set(node) == {"path"}:
        return node["path"]
    kind = "folder" if node.get("type") == "folder" else str(node.get("type") or "?")
    when = str(node.get("modificationTime") or node.get("creationTime") or "")[:16].replace("T", " ")
    shared = ", shared" if node.get("isShared") else ""
    return f"{_name(node)}  ({kind}, {_size(node)}, changed {when or '?'}{shared})"


def list_files(a: dict) -> str:
    path = _drive_path(a.get("path") or "/my-files")
    args = ["filesystem", "list", path]
    if a.get("type") in ("file", "folder"):
        args[2:2] = ["-t", a["type"]]
    items = _json(run(args))
    if not isinstance(items, list):
        return f"Error: unexpected answer from Proton Drive for {path}"
    if not items:
        return f"{path} is empty."
    lines = [_line(i) if isinstance(i, dict) else str(i) for i in items[:MAX_LIST]]
    more = f"\n... and {len(items) - MAX_LIST} more" if len(items) > MAX_LIST else ""
    return f"{path} ({len(items)} item{'s' if len(items) != 1 else ''}):\n" + "\n".join(lines) + more


def file_info(a: dict) -> str:
    path = _drive_path(a.get("path"))
    info = _json(run(["filesystem", "info", path]))
    if not isinstance(info, dict):
        return f"Error: unexpected answer from Proton Drive for {path}"
    keep = {k: info.get(k) for k in ("type", "mediaType", "isShared", "isSharedByUrl", "creationTime",
                                     "modificationTime", "trashTime", "directRole") if info.get(k) not in (None, "")}
    return f"{path}: {_line(info)}\n" + json.dumps(keep, ensure_ascii=False, default=str)


def _summary(text: str, what: str) -> str:
    data = _json(text)
    return f"{what}.\n" + (json.dumps(data, ensure_ascii=False, default=str)[:3000] if data is not None else text[:3000])


def download(a: dict) -> str:
    paths = [_drive_path(p) for p in _list(a.get("paths") or a.get("path"))]
    if not paths:
        raise DriveError("give `paths`: the Proton Drive files or folders to download")
    to = _local(a.get("to") or ".", must_exist=False)
    to.mkdir(parents=True, exist_ok=True)
    out = run(["filesystem", "download", "-f", "rename", "-d", "merge", *paths, str(to)], TRANSFER_TIMEOUT)
    return _summary(out, f"Downloaded {len(paths)} item(s) into {to}")


def upload(a: dict) -> str:
    files = [_local(p, must_exist=True) for p in _list(a.get("files") or a.get("file"))]
    if not files:
        raise DriveError("give `files`: the workspace files or folders to upload")
    folder = _drive_path(a.get("folder"))
    strategy = "create-new-revision" if a.get("replace_existing") is True else "rename"
    out = run(["filesystem", "upload", "-f", strategy, "-d", "merge", *map(str, files), folder], TRANSFER_TIMEOUT)
    return _summary(out, f"Uploaded {len(files)} item(s) to {folder}")


def create_folder(a: dict) -> str:
    parent, name = _drive_path(a.get("parent")), str(a.get("name") or "").strip()
    if not name or "/" in name:
        raise DriveError("give a folder `name` without /")
    run(["filesystem", "create-folder", parent, name])
    return f"Created {parent.rstrip('/')}/{name}"


def trash(a: dict) -> str:
    paths = [_drive_path(p) for p in _list(a.get("paths") or a.get("path"))]
    if not paths:
        raise DriveError("give `paths`: the Proton Drive items to move to the trash")
    results = _json(run(["filesystem", "trash", *paths]))
    if isinstance(results, list):
        bad = [r for r in results if isinstance(r, dict) and r.get("ok") is False]
        if bad:
            return "Error: some items were not moved to the trash: " + json.dumps(bad, ensure_ascii=False)[:1500]
    return f"Moved to Proton Drive's trash (restorable): {', '.join(paths)}"


def share_status(a: dict) -> str:
    path = _drive_path(a.get("path"))
    return f"{path} sharing:\n" + run(["sharing", "status", path])[:3000]


def share(a: dict) -> str:
    path = _drive_path(a.get("path"))
    emails = _list(a.get("emails") or a.get("email"))
    if not emails:
        raise DriveError("give `emails`: who to invite")
    role = a.get("role") if a.get("role") in ("viewer", "editor") else "viewer"
    args = ["sharing", "invite", *[x for e in emails for x in ("-u", e)], "-r", role]
    if str(a.get("message") or "").strip():
        args += ["-m", str(a["message"]).strip()]
    run([*args, path])
    return f"Invited {', '.join(emails)} as {role} to {path}"


HANDLERS = {"list_files": list_files, "file_info": file_info, "download": download, "upload": upload,
            "create_folder": create_folder, "trash": trash, "share_status": share_status, "share": share}


def call(tool: str, args: dict) -> str:
    """The built-in's handler: one tool call, one `proton-drive` run."""
    fn = HANDLERS.get(tool)
    if fn is None:
        return f"Error: unknown tool {tool!r}"
    try:
        return fn(dict(args or {}))
    except DriveError as e:
        return f"Error: {e}"
    except OSError as e:
        return f"Error: Proton Drive: {type(e).__name__}: {e}"


if __name__ == "__main__":  # quick check: python tools/dl_proton_drive.py  -> the roots
    print(call("list_files", {"path": "/"}))
