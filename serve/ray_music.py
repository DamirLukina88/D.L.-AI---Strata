"""Ray's built-in Music backend: Deezer original FLAC / MP3 320 downloader, YouTube audio converter,
~/Music library browser & soft-trash, Strawberry PC launch, and automatic streaming sync to the
Android companion app (/sdcard/Music -> Poweramp).

Fork-only (upstream Strata has no such routes); serve/server.py delegates /api/music/* and
/v1/ray/music/stream to handle_get / handle_post.  Stdlib only; uses ffmpeg/ffprobe and runs
yt-dlp and streamrip (`rip`) via PATH or `uvx` automatically.
"""
from __future__ import annotations

import json
import os
import queue as queue_mod
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from serve.late import server as _server

AUDIO_EXTS = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac"}
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MUSIC_STREAM_PATH = "/v1/ray/music/stream"
ARL_RE = re.compile(r"^[A-Za-z0-9_-]{60,400}$")
DEEZER_LINK_RE = re.compile(
    r"^https?://(?:www\.)?deezer\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?(track|album|playlist|artist)/(\d+)",
    re.I,
)
SHORT_DEEZER_RE = re.compile(r"^https?://(link\.deezer\.com|deezer\.page\.link)/", re.I)
YOUTUBE_URL_RE = re.compile(r"^https?://([\w-]+\.)?(youtube\.com|youtu\.be|youtube-nocookie\.com)/", re.I)
DL_PROGRESS_RE = re.compile(r"\[download\]\s+([\d.]+)%")
POSTPROC_RE = re.compile(r"ExtractAudio|Converting|Post-process|EmbedThumbnail|Metadata", re.I)


class Cancelled(Exception):
    pass


def _tilde(p: Path | str | None) -> str | None:
    if not p:
        return None
    s = str(p)
    home = str(Path.home())
    if s == home:
        return "~"
    if s.startswith(home + os.sep):
        return "~" + s[len(home):]
    return s


def _clean_name(s: Any) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(s or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")[:150]
    return cleaned or "Unknown"


def _pad2(n: Any) -> str:
    try:
        return f"{int(n):02d}"
    except (TypeError, ValueError):
        return "00"


def _parse_format(f: Any) -> tuple[str, int | None]:
    m = re.match(r"^(flac|mp3)(?:-(\d+))?$", str(f or "flac").strip().lower())
    if not m:
        return ("flac", None)
    codec = m.group(1)
    if codec == "mp3":
        kbps = int(m.group(2) or 320)
        if kbps in (128, 192, 256, 320):
            return ("mp3", kbps)
        return ("mp3", 320)
    return ("flac", None)


def _last_lines(out: str, n: int = 2) -> str:
    lines = [ln.strip() for ln in str(out or "").strip().splitlines() if ln.strip()]
    return " ".join(lines[-n:])[:300]


def _set_toml_key(text: str, section: str, key: str, literal: str) -> str:
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == f"[{section}]"), -1)
    if start < 0:
        return f"{text.rstrip()}\n\n[{section}]\n{key} = {literal}\n"
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^\s*\[", lines[i])), len(lines))
    key_re = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for i in range(start + 1, end):
        if key_re.match(lines[i]):
            lines[i] = f"{key} = {literal}"
            return "\n".join(lines)
    lines.insert(start + 1, f"{key} = {literal}")
    return "\n".join(lines)


def _get_toml_string(text: str, section: str, key: str) -> str:
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == f"[{section}]"), -1)
    if start < 0:
        return ""
    pat = re.compile(rf'^\s*{re.escape(key)}\s*=\s*"([^"]*)"')
    for i in range(start + 1, len(lines)):
        if re.match(r"^\s*\[", lines[i]):
            break
        m = pat.match(lines[i])
        if m:
            return m.group(1).strip()
    return ""


def _http_json(url: str, headers: dict[str, str] | None = None, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "RayMusic/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_download(url: str, dest: Path, timeout: float = 25.0) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "RayMusic/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        dest.write_bytes(resp.read())


def _deezer_api(path: str) -> dict:
    data = _http_json("https://api.deezer.com" + path)
    if isinstance(data, dict) and data.get("error"):
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise ValueError(f"Deezer: {msg or 'error'}")
    return data


def _audio_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    found = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    return sorted(found)


def _run_cmd(
    cmd: list[str],
    *,
    on_line=None,
    timeout_s: float = 1800.0,
    cwd: Path | None = None,
    job: dict | None = None,
) -> tuple[int, str]:
    if job is not None and job.get("cancelled"):
        return (-1, "cancelled")
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    env.pop("FORCE_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
    except OSError as e:
        return (-1, str(e))

    if job is not None:
        job["proc"] = proc

    out_chunks: list[str] = []
    out_len = 0
    timed_out = False

    def _kill():
        nonlocal timed_out
        timed_out = True
        try:
            proc.kill()
        except OSError:
            pass

    timer = threading.Timer(timeout_s, _kill)
    timer.daemon = True
    timer.start()
    try:
        assert proc.stdout is not None
        buf = ""
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            text = ANSI_RE.sub("", chunk.decode("utf-8", errors="replace"))
            out_chunks.append(text)
            out_len += len(text)
            if out_len > 200_000:
                joined = "".join(out_chunks)[-100_000:]
                out_chunks = [joined]
                out_len = len(joined)
            if on_line is not None:
                buf += text
                parts = re.split(r"[\r\n]+", buf)
                buf = parts[-1]
                for ln in parts[:-1]:
                    if ln.strip():
                        on_line(ln.strip())
        if on_line is not None and buf.strip():
            on_line(buf.strip())
        code = proc.wait()
    finally:
        timer.cancel()
        if job is not None and job.get("proc") is proc:
            job["proc"] = None

    out = "".join(out_chunks)
    if timed_out:
        return (-1, out + "\ntimed out")
    return (code, out)


class MusicManager:
    """Manages local FLAC downloads, ~/Music library browsing/trash, and automatic phone sync."""

    def __init__(
        self,
        music_dir: Path | None = None,
        config_dir: Path | None = None,
        state_dir: Path | None = None,
    ):
        self.music_dir = (
            music_dir
            or Path(os.environ.get("MUSIC_DIR") or (Path.home() / "Music"))
        ).expanduser().resolve()
        self.staging_dir = self.music_dir / ".staging"
        self.trash_dir = self.music_dir / ".trash"
        self.config_dir = (
            config_dir
            or Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "local-flac-downloader"
        ).expanduser()
        self.rip_config = self.config_dir / "streamrip.toml"
        self.settings_file = self.config_dir / "settings.json"
        self.state_dir = (
            state_dir
            or Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")) / "dl-ai"
        ).expanduser()
        self.pending_sync_file = self.state_dir / "music-sync-pending.json"

        self._lock = threading.Lock()
        self._tool_lock = threading.Lock()
        self._tools: dict[str, Any] | None = None
        self._account: dict[str, Any] = {"set": False, "checked": False}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._job_order: list[str] = []
        self._queue: queue_mod.Queue[tuple[dict[str, Any], dict[str, Any]]] = queue_mod.Queue()
        self._worker_started = False

        self._sync_lock = threading.Lock()
        self._sync_running = False
        self._last_sync_attempt = 0.0
        self._sync_status: dict[str, Any] = {"running": False, "last_result": "", "last_at": 0}
        self._settings: dict[str, Any] = self._load_settings()
        self._pending_sync: list[str] = self._load_pending_sync()

        # Clean stale staging folder from previous runs
        if self.staging_dir.exists():
            shutil.rmtree(self.staging_dir, ignore_errors=True)

    # ------------------------------------------------------------ settings & pending sync persistence
    def _load_settings(self) -> dict[str, Any]:
        defaults = {"auto_sync_phone": True}
        try:
            if self.settings_file.is_file():
                data = json.loads(self.settings_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    defaults.update({k: v for k, v in data.items() if k in defaults})
        except (OSError, ValueError):
            pass
        return defaults

    def _save_settings(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.settings_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._settings, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.settings_file)

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "auto_sync_phone" in patch:
                self._settings["auto_sync_phone"] = bool(patch["auto_sync_phone"])
            self._save_settings()
            return dict(self._settings)

    def _load_pending_sync(self) -> list[str]:
        try:
            if self.pending_sync_file.is_file():
                data = json.loads(self.pending_sync_file.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [str(x) for x in data if isinstance(x, str) and x.strip()]
        except (OSError, ValueError):
            pass
        return []

    def _save_pending_sync_locked(self) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.pending_sync_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._pending_sync, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.pending_sync_file)
        except OSError:
            pass

    def queue_for_phone_sync(self, rel_paths: list[str]) -> None:
        added = False
        with self._sync_lock:
            existing = set(self._pending_sync)
            for p in rel_paths:
                norm = p.strip().lstrip("/").replace("\\", "/")
                if norm and norm not in existing:
                    self._pending_sync.append(norm)
                    existing.add(norm)
                    added = True
            if added:
                self._save_pending_sync_locked()
        if added and self.get_settings().get("auto_sync_phone", True):
            self.on_phone_online(force=True)

    def pending_sync_list(self) -> list[str]:
        with self._sync_lock:
            return list(self._pending_sync)

    # ------------------------------------------------------------ tools & ARL
    def tools(self, refresh: bool = False) -> dict[str, Any]:
        with self._tool_lock:
            if self._tools is not None and not refresh:
                return dict(self._tools)
        t = self._detect_tools()
        with self._tool_lock:
            self._tools = t
            return dict(t)

    def _detect_tools(self) -> dict[str, Any]:
        uvx = shutil.which("uvx")
        t: dict[str, Any] = {
            "ffmpeg": shutil.which("ffmpeg"),
            "ffprobe": shutil.which("ffprobe"),
            "uvx": uvx,
            "ytdlp": None,
            "ytdlpVia": None,
            "ytdlpJs": False,
            "rip": None,
            "ripVia": None,
            "ripDefaultConfig": None,
            "strawberry": shutil.which("strawberry"),
        }
        if os.environ.get("YTDLP"):
            t["ytdlp"] = [os.environ["YTDLP"]]
            t["ytdlpVia"] = "YTDLP setting"
        elif shutil.which("yt-dlp"):
            t["ytdlp"] = [shutil.which("yt-dlp")]
            t["ytdlpVia"] = "installed"
        elif uvx:
            t["ytdlp"] = [uvx, "--from", "yt-dlp[default]", "yt-dlp"]
            t["ytdlpVia"] = "uv"
        if t["ytdlp"]:
            code, out = _run_cmd([*t["ytdlp"], "--help"], timeout_s=180.0)
            if code != 0:
                t["ytdlp"] = None
                t["ytdlpVia"] = None
            else:
                t["ytdlpJs"] = "--js-runtimes" in out

        rip_candidates: list[list[str]] = []
        if os.environ.get("STREAMRIP"):
            rip_candidates.append([os.environ["STREAMRIP"]])
        if shutil.which("rip"):
            rip_candidates.append([shutil.which("rip")])
        if uvx:
            rip_candidates.append([uvx, "--from", "streamrip", "rip"])
        for cand in rip_candidates:
            code, out = _run_cmd([*cand, "config", "path"], timeout_s=180.0)
            m = re.search(r"Config path:\s*'([^']+)'", out)
            if code == 0 and m:
                t["rip"] = cand
                t["ripVia"] = "uv" if cand[0] == uvx else "installed"
                t["ripDefaultConfig"] = m.group(1)
                break
        return t

    def read_arl(self) -> str:
        try:
            return _get_toml_string(self.rip_config.read_text(encoding="utf-8"), "deezer", "arl")
        except OSError:
            return ""

    def write_rip_config(self, arl: str) -> None:
        t = self.tools()
        if self.rip_config.is_file():
            text = self.rip_config.read_text(encoding="utf-8")
        elif t.get("ripDefaultConfig") and Path(t["ripDefaultConfig"]).is_file():
            text = Path(t["ripDefaultConfig"]).read_text(encoding="utf-8")
        else:
            raise RuntimeError("streamrip is not available (install uv or streamrip), so the Deezer login cannot be saved")

        self.staging_dir.mkdir(parents=True, exist_ok=True)
        settings = [
            ("deezer", "arl", json.dumps(arl)),
            ("deezer", "quality", "2"),
            ("deezer", "use_deezloader", "false"),
            ("deezer", "deezloader_warnings", "false"),
            ("downloads", "folder", json.dumps(str(self.staging_dir))),
            ("downloads", "source_subdirectories", "false"),
            ("database", "downloads_enabled", "false"),
            ("database", "failed_downloads_enabled", "false"),
            ("conversion", "enabled", "false"),
            ("artwork", "embed", "true"),
            ("artwork", "save_artwork", "false"),
            ("filepaths", "add_singles_to_folder", "false"),
            ("cli", "progress_bars", "false"),
            ("misc", "check_for_updates", "false"),
        ]
        for sec, k, val in settings:
            text = _set_toml_key(text, sec, k, val)
        self.config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.rip_config.write_text(text, encoding="utf-8")
        os.chmod(self.rip_config, 0o600)

    def check_account(self) -> dict[str, Any]:
        arl = self.read_arl()
        if not arl:
            self._account = {"set": False, "checked": True}
            return dict(self._account)
        try:
            data = _http_json(
                "https://www.deezer.com/ajax/gw-light.php?method=deezer.getUserData&api_version=1.0&input=3&api_token=null",
                headers={"Cookie": f"arl={arl}"},
                timeout=15.0,
            )
            res = data.get("results") or {}
            user = res.get("USER") or {}
            opts = user.get("OPTIONS") or {}
            if not int(user.get("USER_ID") or 0):
                self._account = {"set": True, "checked": True, "valid": False}
            else:
                self._account = {
                    "set": True,
                    "checked": True,
                    "valid": True,
                    "lossless": bool(opts.get("web_lossless") or opts.get("mobile_lossless")),
                    "hq": bool(opts.get("web_hq") or opts.get("mobile_hq")),
                    "offer": res.get("OFFER_NAME") or None,
                    "country": opts.get("license_country") or None,
                }
        except Exception as e:
            self._account = {"set": True, "checked": True, "valid": None, "error": f"Could not reach Deezer: {e}"}
        return dict(self._account)

    def public_status(self, refresh: bool = False) -> dict[str, Any]:
        t = self.tools(refresh=refresh)
        if refresh or not self._account.get("checked"):
            self.check_account()
        phone_connected = False
        try:
            phone_connected = bool(_server().PHONE_BRIDGE.get_status().get("connected"))
        except Exception:
            pass
        with self._sync_lock:
            pending_count = len(self._pending_sync)
            sync_info = dict(self._sync_status)
        acc = self._account
        return {
            "helper": True,
            "ffmpeg": bool(t.get("ffmpeg") and t.get("ffprobe")),
            "ytdlp": t.get("ytdlpVia"),
            "streamrip": t.get("ripVia"),
            "strawberry": bool(t.get("strawberry")),
            "music": _tilde(self.music_dir),
            "music_abs": str(self.music_dir),
            "settings": self.get_settings(),
            "phone": {
                "connected": phone_connected,
                "pending_sync": pending_count,
                "syncing": sync_info.get("running", False),
                "last_sync_result": sync_info.get("last_result", ""),
            },
            "account": {
                "set": bool(acc.get("set")),
                "checked": bool(acc.get("checked")),
                "valid": acc.get("valid"),
                "lossless": bool(acc.get("lossless")),
                "hq": bool(acc.get("hq")),
                "offer": acc.get("offer"),
                "country": acc.get("country"),
                "error": acc.get("error"),
            },
        }

    def update_tools(self) -> list[str]:
        t = self.tools()
        lines: list[str] = []
        uvx = t.get("uvx")
        if not uvx:
            lines.append("uv is not installed, so tools can’t be updated from here.")
        else:
            def _refresh(name: str, pkg: str, bin_name: str):
                code, out = _run_cmd([uvx, "--refresh", "--from", pkg, bin_name, "--version"], timeout_s=600.0)
                lines.append(f"{name}: {_last_lines(out, 1)}" if code == 0 else f"{name}: update failed ({_last_lines(out, 1)})")

            if t.get("ytdlpVia") == "uv":
                _refresh("yt-dlp", "yt-dlp[default]", "yt-dlp")
            elif t.get("ytdlpVia"):
                lines.append("yt-dlp is installed on your system: update it with your package manager.")
            if t.get("ripVia") == "uv":
                _refresh("streamrip", "streamrip", "rip")
            elif t.get("ripVia"):
                lines.append("streamrip is installed on your system: update it with your package manager.")
        self.tools(refresh=True)
        return lines

    # ------------------------------------------------------------ Deezer link & catalogue helpers
    def parse_deezer_link(self, url: str) -> dict[str, str]:
        u = str(url or "").strip()
        if SHORT_DEEZER_RE.match(u):
            req = urllib.request.Request(u, headers={"User-Agent": "RayMusic/1.0"})
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                u = resp.geturl()
        m = DEEZER_LINK_RE.match(u)
        if not m:
            raise ValueError("That is not a Deezer link. Paste a song, album or artist link like https://www.deezer.com/album/123…")
        return {"type": m.group(1).lower(), "id": m.group(2)}

    def deezer_search(self, query: str, kind: str = "track", limit: int = 25) -> dict:
        q = str(query or "").strip()
        if not q:
            raise ValueError("Search query is required")
        limit = max(1, min(int(limit or 25), 50))
        endpoint = {"album": "/search/album", "artist": "/search/artist"}.get(kind, "/search")
        return _deezer_api(f"{endpoint}?q={urllib.parse.quote(q)}&limit={limit}")

    def deezer_info(self, kind: str, item_id: str, sub: str = "", limit: int = 500) -> dict:
        if kind not in ("track", "album", "artist"):
            raise ValueError("kind must be track, album, or artist")
        if not re.fullmatch(r"\d+", str(item_id or "")):
            raise ValueError("Invalid Deezer id")
        if sub:
            if sub not in ("tracks", "albums"):
                raise ValueError("sub must be tracks or albums")
            lim = max(1, min(int(limit or 500), 500))
            return _deezer_api(f"/{kind}/{item_id}/{sub}?limit={lim}")
        return _deezer_api(f"/{kind}/{item_id}")

    # ------------------------------------------------------------ path safety & library browsing
    def resolve_music_path(self, rel_path: str, *, allow_root: bool = False) -> Path | None:
        raw = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
        if not raw:
            return self.music_dir if allow_root else None
        if "\x00" in raw:
            return None
        parts = Path(raw).parts
        if any(p in ("..", ".staging", ".trash") or p.startswith(".") for p in parts):
            return None
        try:
            target = (self.music_dir / raw).resolve()
            target.relative_to(self.music_dir)
            if target == self.music_dir and not allow_root:
                return None
            return target
        except (OSError, ValueError):
            return None

    def list_library(self, rel_path: str = "", query: str = "") -> dict[str, Any]:
        self.music_dir.mkdir(parents=True, exist_ok=True)
        base = self.resolve_music_path(rel_path, allow_root=True)
        if base is None or not base.exists():
            raise ValueError("Folder not found in music library")
        q = str(query or "").strip().lower()
        pending = set(self.pending_sync_list())
        items: list[dict[str, Any]] = []

        if q:
            for p in sorted(base.rglob("*")):
                if any(part.startswith(".") for part in p.relative_to(self.music_dir).parts):
                    continue
                if p.is_file() and p.suffix.lower() not in AUDIO_EXTS:
                    continue
                rel = str(p.relative_to(self.music_dir)).replace("\\", "/")
                if q in rel.lower():
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    items.append({
                        "name": p.name,
                        "path": rel,
                        "is_dir": p.is_dir(),
                        "size": 0 if p.is_dir() else st.st_size,
                        "mtime": int(st.st_mtime),
                        "ext": p.suffix.lower(),
                        "pending_sync": rel in pending,
                    })
                    if len(items) >= 300:
                        break
        else:
            children = sorted(base.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            for p in children:
                if p.name.startswith("."):
                    continue
                if p.is_file() and p.suffix.lower() not in AUDIO_EXTS:
                    continue
                try:
                    st = p.stat()
                    rel = str(p.relative_to(self.music_dir)).replace("\\", "/")
                    track_count = 0
                    if p.is_dir():
                        track_count = sum(
                            1 for c in p.rglob("*")
                            if c.is_file() and c.suffix.lower() in AUDIO_EXTS and not any(part.startswith(".") for part in c.relative_to(p).parts)
                        )
                except OSError:
                    continue
                items.append({
                    "name": p.name,
                    "path": rel,
                    "is_dir": p.is_dir(),
                    "size": 0 if p.is_dir() else st.st_size,
                    "tracks": track_count,
                    "mtime": int(st.st_mtime),
                    "ext": p.suffix.lower(),
                    "pending_sync": rel in pending,
                })

        cur_rel = "" if base == self.music_dir else str(base.relative_to(self.music_dir)).replace("\\", "/")
        return {
            "root": _tilde(self.music_dir),
            "path": cur_rel,
            "query": q,
            "items": items,
            "pending_sync": len(pending),
        }

    def trash_library_item(self, rel_path: str) -> dict[str, Any]:
        target = self.resolve_music_path(rel_path, allow_root=False)
        if target is None or not target.exists():
            raise ValueError(f"Music item not found: {rel_path}")
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = self.trash_dir / f"{stamp}-{target.name}"
        i = 1
        while dest.exists():
            dest = self.trash_dir / f"{stamp}-{i}-{target.name}"
            i += 1
        shutil.move(str(target), str(dest))
        rel = str(target.relative_to(self.music_dir)).replace("\\", "/")
        with self._sync_lock:
            self._pending_sync = [x for x in self._pending_sync if x != rel and not x.startswith(rel + "/")]
            self._save_pending_sync_locked()
        return {"ok": True, "deleted": rel, "trashed_to": _tilde(dest)}

    def play_in_strawberry(self, rel_path: str, append: bool = False) -> dict[str, Any]:
        target = self.resolve_music_path(rel_path, allow_root=False)
        if target is None or not target.exists():
            raise ValueError(f"Music item not found: {rel_path}")
        binary = shutil.which("strawberry")
        if not binary:
            raise RuntimeError("Strawberry is not installed on this PC")
        files = _audio_files(target) if target.is_dir() else [target]
        if not files:
            raise ValueError("No audio files found in that folder")
        flag = "--append" if append else "--load"
        cmd = [binary, flag, *[str(f) for f in files]]
        if shutil.which("systemd-run"):
            cmd = ["systemd-run", "--user", "--scope", "--quiet", "--unit", f"ray-strawberry-{os.getpid()}-{int(time.time()*1000)%10000}"] + cmd
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        if not append:
            time.sleep(0.4)
            subprocess.Popen([binary, "--play"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "count": len(files), "path": str(target.relative_to(self.music_dir)).replace("\\", "/")}

    # ------------------------------------------------------------ phone auto-sync & manual sync
    def on_phone_online(self, force: bool = False) -> None:
        if not self.get_settings().get("auto_sync_phone", True):
            return
        with self._sync_lock:
            if self._sync_running or not self._pending_sync:
                return
            now = time.monotonic()
            if not force and (now - self._last_sync_attempt) < 30.0:
                return
            self._sync_running = True
            self._last_sync_attempt = now
            self._sync_status["running"] = True
        t = threading.Thread(target=self._flush_pending_sync_bg, name="ray-music-sync", daemon=True)
        t.start()

    def _flush_pending_sync_bg(self) -> None:
        try:
            self.sync_to_phone(pending_only=True)
        except Exception as e:
            with self._sync_lock:
                self._sync_status["last_result"] = f"Sync error: {e}"
                self._sync_status["last_at"] = int(time.time())
        finally:
            with self._sync_lock:
                self._sync_running = False
                self._sync_status["running"] = False

    def _collect_sync_files(self, rel_path: str = "", pending_only: bool = False, all_missing: bool = False) -> list[str]:
        if rel_path:
            target = self.resolve_music_path(rel_path, allow_root=False)
            if target is None or not target.exists():
                raise ValueError(f"Music item not found: {rel_path}")
            files = _audio_files(target) if target.is_dir() else [target]
            return [str(f.relative_to(self.music_dir)).replace("\\", "/") for f in files]
        if pending_only:
            out: list[str] = []
            for p in self.pending_sync_list():
                t = self.resolve_music_path(p)
                if t and t.is_file():
                    out.append(p)
            return out
        if all_missing:
            return [
                str(f.relative_to(self.music_dir)).replace("\\", "/")
                for f in _audio_files(self.music_dir)
                if not any(part.startswith(".") for part in f.relative_to(self.music_dir).parts)
            ]
        return []

    def sync_to_phone(
        self,
        rel_path: str = "",
        *,
        pending_only: bool = False,
        all_missing: bool = False,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        bridge = _server().PHONE_BRIDGE
        if not bridge.get_status().get("connected"):
            if rel_path:
                files = self._collect_sync_files(rel_path=rel_path)
                self.queue_for_phone_sync(files)
                return {
                    "ok": False,
                    "queued": len(files),
                    "message": f"Phone is offline; queued {len(files)} file(s) to sync automatically when it reconnects.",
                }
            return {"ok": False, "synced": 0, "message": "Phone is offline."}

        files = self._collect_sync_files(rel_path=rel_path, pending_only=pending_only, all_missing=all_missing)
        if not files:
            with self._sync_lock:
                self._pending_sync = []
                self._save_pending_sync_locked()
            return {"ok": True, "synced": 0, "skipped": 0, "message": "Nothing to sync."}

        # Delta check via phone manifest when doing full-library sync
        if all_missing and not overwrite:
            raw_manifest = bridge.enqueue_call("phone_music_files", {"action": "manifest"}, timeout=25.0)
            if raw_manifest:
                try:
                    m = json.loads(raw_manifest)
                    if isinstance(m, dict) and isinstance(m.get("files"), dict):
                        remote_sizes = m["files"]
                        filtered = []
                        for rel in files:
                            local_f = self.resolve_music_path(rel)
                            if local_f and local_f.is_file():
                                if remote_sizes.get(rel) != local_f.stat().st_size:
                                    filtered.append(rel)
                        files = filtered
                except ValueError:
                    pass

        if not files:
            with self._sync_lock:
                self._sync_status["last_result"] = "Phone library is already up to date."
                self._sync_status["last_at"] = int(time.time())
            return {"ok": True, "synced": 0, "skipped": 0, "message": "Phone library is already up to date."}

        synced: list[str] = []
        failed: list[str] = []
        # Send in batches of up to 8 files so each relay round stays comfortably under timeout
        batch_size = 8
        for i in range(0, len(files), batch_size):
            batch = files[i : i + batch_size]
            res = bridge.enqueue_call(
                "phone_music_files",
                {"action": "sync_from_pc", "files": batch, "overwrite": overwrite},
                timeout=max(45.0, 20.0 * len(batch)),
            )
            if not res or res.startswith("Error"):
                failed.extend(batch)
            else:
                synced.extend(batch)

        if synced:
            synced_set = set(synced)
            with self._sync_lock:
                self._pending_sync = [x for x in self._pending_sync if x not in synced_set]
                self._save_pending_sync_locked()

        msg = f"Synced {len(synced)} file(s) to phone (/sdcard/Music)"
        if failed:
            msg += f" ({len(failed)} failed)"
        with self._sync_lock:
            self._sync_status["last_result"] = msg
            self._sync_status["last_at"] = int(time.time())
        return {"ok": len(failed) == 0, "synced": len(synced), "failed": len(failed), "files": synced, "message": msg}

    # ------------------------------------------------------------ ffmpeg / ffprobe / yt-dlp / streamrip
    def _probe(self, t: dict[str, Any], file_path: Path) -> dict[str, Any]:
        if not t.get("ffprobe"):
            return {}
        code, out = _run_cmd(
            [
                t["ffprobe"], "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=codec_name,sample_rate,bits_per_raw_sample,bit_rate",
                "-of", "json", str(file_path),
            ],
            timeout_s=60.0,
        )
        if code != 0:
            return {}
        try:
            streams = json.loads(out).get("streams") or []
            return streams[0] if streams else {}
        except ValueError:
            return {}

    def _tags_of(self, t: dict[str, Any], file_path: Path) -> dict[str, str]:
        if not t.get("ffprobe"):
            return {}
        code, out = _run_cmd(
            [t["ffprobe"], "-v", "error", "-show_entries", "format_tags", "-of", "json", str(file_path)],
            timeout_s=60.0,
        )
        if code != 0:
            return {}
        try:
            tags = (json.loads(out).get("format") or {}).get("tags") or {}
            return {str(k).lower(): str(v) for k, v in tags.items()}
        except ValueError:
            return {}

    def _ffmpeg_finish(
        self,
        t: dict[str, Any],
        job: dict[str, Any],
        inp: Path,
        out: Path,
        codec: str,
        kbps: int | None,
        *,
        meta: dict[str, Any] | None = None,
        cover: Path | None = None,
        force_encode: bool = False,
    ) -> None:
        if not t.get("ffmpeg"):
            raise RuntimeError("ffmpeg is not installed")
        args = [t["ffmpeg"], "-hide_banner", "-loglevel", "error", "-y", "-i", str(inp)]
        if cover:
            args.extend(["-i", str(cover)])
        args.extend(["-map", "0:a"])
        if cover:
            args.extend(["-map", "1:v"])
        else:
            args.extend(["-map", "0:v?"])
        in_ext = inp.suffix.lower()
        if codec == "mp3":
            args.extend(["-c:a", "copy" if (in_ext == ".mp3" and not force_encode) else "libmp3lame",
                         "-b:a", f"{kbps or 320}k", "-id3v2_version", "3"])
        else:
            args.extend(["-c:a", "copy" if in_ext == ".flac" else "flac"])
        args.extend(["-c:v", "mjpeg" if cover else "copy", "-disposition:v", "attached_pic"])
        if meta:
            args.extend(["-map_metadata", "-1"])
            for k in ("title", "artist", "album", "track", "disc", "date", "album_artist"):
                if meta.get(k):
                    args.extend(["-metadata", f"{k}={meta[k]}"])
        args.append(str(out))
        code, stderr = _run_cmd(args, job=job)
        if job.get("cancelled"):
            raise Cancelled()
        if code != 0:
            raise RuntimeError("ffmpeg failed: " + stderr[-300:])

    def _library_path(self, meta: dict[str, Any], ext: str) -> Path:
        discs = int(meta.get("discs") or 1)
        disc = int(meta.get("disc") or 1)
        pos = meta.get("position") or 1
        num = f"{disc}-{_pad2(pos)}" if discs > 1 else _pad2(pos)
        artist_dir = _clean_name(meta.get("albumArtist") or meta.get("artist"))
        album_dir = _clean_name(meta.get("album"))
        title = _clean_name(meta.get("title"))
        return self.music_dir / artist_dir / album_dir / f"{num} {title}.{ext}"

    def _move_into(self, src: Path, target: Path) -> bool:
        """Move src to target without overwriting. Returns True if newly saved, False if already present."""
        if target.exists():
            src.unlink(missing_ok=True)
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(target))
        return True

    def _ytdlp_base(self, t: dict[str, Any]) -> list[str]:
        if not t.get("ytdlp"):
            raise RuntimeError("yt-dlp is not available (install yt-dlp or uv)")
        args = [*t["ytdlp"], "--newline", "--no-playlist", "--no-warnings"]
        if t.get("ytdlpJs") and shutil.which("node"):
            args.extend(["--js-runtimes", f"node:{shutil.which('node')}"])
        if t.get("ffmpeg"):
            args.extend(["--ffmpeg-location", str(Path(t["ffmpeg"]).parent)])
        return args

    def _yt_quality(self, codec: str, kbps: int | None) -> list[str]:
        if codec == "mp3":
            return ["--audio-format", "mp3", "--audio-quality", f"{kbps or 320}K"]
        return ["--audio-format", "flac", "--audio-quality", "0"]

    def _progress_cb(self, job: dict[str, Any], lo: int, hi: int):
        def _on_line(line: str):
            m = DL_PROGRESS_RE.search(line)
            if m:
                job["progress"] = round(lo + (hi - lo) * float(m.group(1)) / 100.0)
                job["message"] = "Downloading audio…"
            elif POSTPROC_RE.search(line):
                job["message"] = "Converting…"
        return _on_line

    def _deezer_track_info(self, track_id: str) -> dict[str, Any]:
        d = _deezer_api(f"/track/{track_id}")
        album_artist = (d.get("artist") or {}).get("name")
        discs = int(d.get("disk_number") or 1)
        alb = d.get("album") or {}
        if alb.get("id"):
            try:
                a = _deezer_api(f"/album/{alb['id']}")
                album_artist = (a.get("artist") or {}).get("name") or album_artist
                for tr in (a.get("tracks") or {}).get("data") or []:
                    discs = max(discs, int(tr.get("disk_number") or 1))
            except Exception:
                pass
        return {
            "id": d.get("id"),
            "title": d.get("title"),
            "artist": (d.get("artist") or {}).get("name"),
            "albumArtist": album_artist,
            "album": alb.get("title") or d.get("title"),
            "cover": alb.get("cover_xl") or alb.get("cover_big"),
            "duration": d.get("duration"),
            "position": d.get("track_position") or 1,
            "disc": int(d.get("disk_number") or 1),
            "discs": discs,
            "date": d.get("release_date"),
            "readable": d.get("readable") is not False,
        }

    def _track_from_youtube(self, t: dict[str, Any], job: dict[str, Any], track: dict[str, Any], codec: str, kbps: int | None, work_dir: Path) -> Path:
        work_dir.mkdir(parents=True, exist_ok=True)
        q = f"{track.get('artist')} - {track.get('title')}"
        base = [*self._ytdlp_base(t), "-x", *self._yt_quality(codec, kbps), "-o", str(work_dir / "yt.%(ext)s")]
        job["message"] = "Finding the song on YouTube…"
        dur = int(track.get("duration") or 0)
        if dur > 0:
            _run_cmd(
                [*base, "--match-filter", f"duration>={max(0, dur - 12)} & duration<={dur + 12}", "--max-downloads", "1", f"ytsearch8:{q}"],
                on_line=self._progress_cb(job, 0, 90),
                job=job,
            )
        if job.get("cancelled"):
            raise Cancelled()
        if not _audio_files(work_dir):
            _run_cmd([*base, f"ytsearch1:{q}"], on_line=self._progress_cb(job, 0, 90), job=job)
        if job.get("cancelled"):
            raise Cancelled()
        got = _audio_files(work_dir)
        if not got:
            raise RuntimeError("Could not find this song on YouTube either")
        cover: Path | None = None
        if track.get("cover"):
            cover = work_dir / "cover.jpg"
            try:
                _http_download(str(track["cover"]), cover)
            except Exception:
                cover = None
        out = work_dir / f"tagged.{codec}"
        job["message"] = "Tagging…"
        self._ffmpeg_finish(
            t, job, got[0], out, codec, kbps,
            meta={
                "title": track.get("title"),
                "artist": track.get("artist"),
                "album": track.get("album"),
                "track": track.get("position"),
                "disc": track.get("disc"),
                "date": track.get("date"),
                "album_artist": track.get("albumArtist"),
            },
            cover=cover,
        )
        return out

    def _deezer_problem(self, t: dict[str, Any], codec: str) -> str | None:
        if not t.get("rip"):
            return "streamrip could not be started (install uv), so Deezer can’t be used."
        if not self._account.get("checked") or (self._account.get("set") and self._account.get("valid") is None):
            self.check_account()
        acc = self._account
        if not acc.get("set"):
            return "No Deezer account is set yet. Add your ARL under “Settings” in the Music tab."
        if acc.get("valid") is False:
            return "Your Deezer login (ARL) is invalid or expired. Copy a fresh one into “Settings”."
        if acc.get("valid") is None:
            return str(acc.get("error") or "Could not check your Deezer account.")
        if codec == "flac" and not acc.get("lossless"):
            plan = "MP3 320 only" if acc.get("hq") else "MP3 128 only"
            return f"Your Deezer plan doesn’t include FLAC (it allows {plan})."
        if codec == "mp3" and not acc.get("hq") and not acc.get("lossless"):
            return "Your Deezer plan doesn’t include MP3 320."
        return None

    def _rip_deezer(self, t: dict[str, Any], job: dict[str, Any], out_dir: Path, codec: str, link: str, on_line=None) -> tuple[int, str]:
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = [*t["rip"], "--config-path", str(self.rip_config), "-f", str(out_dir), "-ndb", "--no-progress",
               "-q", "2" if codec == "flac" else "1", "url", link]
        return _run_cmd(cmd, on_line=on_line, job=job)

    def _accept_deezer_file(
        self, t: dict[str, Any], job: dict[str, Any], file_path: Path, target: Path, codec: str, kbps: int | None, work_dir: Path
    ) -> dict[str, Any]:
        info = self._probe(t, file_path)
        if codec == "flac":
            if info.get("codec_name") != "flac":
                return {"problem": f"Deezer only has it as {info.get('codec_name') or 'a lower quality'}, not FLAC."}
            bits = info.get("bits_per_raw_sample") or "16"
            khz = (float(info["sample_rate"]) / 1000.0) if info.get("sample_rate") else 44.1
            khz_s = f"{khz:g}"
            newly = self._move_into(file_path, target)
            return {"source": f"Deezer — original FLAC ({bits}-bit / {khz_s} kHz)", "newly_saved": newly}
        if info.get("codec_name") == "mp3" and (kbps or 320) == 320:
            newly = self._move_into(file_path, target)
            return {"source": "Deezer — MP3 320 kbps", "newly_saved": newly}
        out = work_dir / f"conv-{file_path.stem}.mp3"
        self._ffmpeg_finish(t, job, file_path, out, "mp3", kbps or 320, force_encode=True)
        file_path.unlink(missing_ok=True)
        newly = self._move_into(out, target)
        return {"source": f"Deezer — MP3 {kbps or 320} kbps", "newly_saved": newly}

    # ------------------------------------------------------------ jobs queue & runners
    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker_started:
                return
            self._worker_started = True
        t = threading.Thread(target=self._worker_loop, name="ray-music-worker", daemon=True)
        t.start()

    def _worker_loop(self) -> None:
        while True:
            job, body = self._queue.get()
            try:
                if job.get("cancelled"):
                    continue
                job["state"] = "working"
                job["message"] = "Starting…"
                job_dir = Path(job["dir"])
                job_dir.mkdir(parents=True, exist_ok=True)
                try:
                    kind = job["kind"]
                    if kind == "deezer":
                        self._job_deezer(job, body)
                    elif kind == "album":
                        self._job_album(job, body)
                    elif kind == "youtube":
                        self._job_youtube(job, body)
                    else:
                        raise ValueError(f"Unknown job kind: {kind}")
                    if job.get("cancelled"):
                        raise Cancelled()
                except Cancelled:
                    job["state"] = "cancelled"
                    job["message"] = "Cancelled"
                except Exception as e:
                    if job.get("cancelled"):
                        job["state"] = "cancelled"
                        job["message"] = "Cancelled"
                    else:
                        job["state"] = "error"
                        job["message"] = str(e)
                finally:
                    job["proc"] = None
                    shutil.rmtree(job_dir, ignore_errors=True)
            finally:
                self._queue.task_done()
                self._prune_old_jobs()

    def _prune_old_jobs(self) -> None:
        cutoff = time.time() - 2 * 3600
        with self._lock:
            dead = [jid for jid, j in self._jobs.items() if j["created"] < cutoff and j["state"] not in ("queued", "working")]
            for jid in dead:
                self._jobs.pop(jid, None)
            self._job_order = [jid for jid in self._job_order if jid in self._jobs]

    def start_job(self, body: dict[str, Any]) -> dict[str, Any]:
        kind = str(body.get("kind") or "").strip().lower()
        if kind not in ("deezer", "album", "youtube"):
            raise ValueError("kind must be deezer, album, or youtube")
        self._ensure_worker()
        jid = str(uuid.uuid4())
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        job: dict[str, Any] = {
            "id": jid,
            "kind": kind,
            "state": "queued",
            "progress": 0,
            "message": "Waiting for the previous download to finish…",
            "source": None,
            "title": None,
            "savedTo": None,
            "openDir": None,
            "missing": 0,
            "saved_rel": [],
            "dir": str(self.staging_dir / jid),
            "created": time.time(),
            "cancelled": False,
            "proc": None,
        }
        with self._lock:
            self._jobs[jid] = job
            self._job_order.append(jid)
        self._queue.put((job, dict(body)))
        return self.public_job(job)

    def get_job(self, jid: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(jid)
            return self.public_job(j) if j else None

    def list_jobs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(reversed(self._job_order[-limit:]))
            return [self.public_job(self._jobs[i]) for i in ids if i in self._jobs]

    def cancel_job(self, jid: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                return None
            if job["state"] in ("queued", "working"):
                job["cancelled"] = True
                if job["state"] == "queued":
                    job["state"] = "cancelled"
                    job["message"] = "Cancelled"
                else:
                    job["message"] = "Cancelling…"
                    proc = job.get("proc")
                    if proc is not None:
                        try:
                            proc.send_signal(signal.SIGTERM)
                        except OSError:
                            pass
            return self.public_job(job)

    def open_job_folder(self, jid: str) -> bool:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                return False
            d = job.get("openDir") or (str(Path(job["savedTo"]).parent) if job.get("savedTo") else None)
        if not d:
            return False
        target = Path(d).resolve()
        try:
            target.relative_to(self.music_dir)
        except ValueError:
            return False
        if not target.exists():
            return False
        opener = "open" if sys.platform == "darwin" else ("explorer" if sys.platform == "win32" else "xdg-open")
        subprocess.Popen([opener, str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True

    def public_job(self, j: dict[str, Any]) -> dict[str, Any]:
        saved_to = j.get("savedTo")
        return {
            "id": j["id"],
            "kind": j["kind"],
            "state": j["state"],
            "progress": j["progress"],
            "message": j["message"],
            "source": j["source"],
            "title": j.get("title"),
            "savedTo": _tilde(saved_to),
            "savedRel": list(j.get("saved_rel") or []),
            "filename": Path(saved_to).name if saved_to else None,
            "missing": j.get("missing") or 0,
        }

    def _finish_saved(self, job: dict[str, Any], target: Path, source: str, already: bool) -> None:
        job["savedTo"] = str(target)
        job["source"] = source
        job["progress"] = 100
        job["state"] = "done"
        job["message"] = "Already in your library" if already else "Saved"
        try:
            rel = str(target.relative_to(self.music_dir)).replace("\\", "/")
            job["saved_rel"] = [rel]
            if not already:
                self.queue_for_phone_sync([rel])
        except ValueError:
            pass

    def _job_deezer(self, job: dict[str, Any], body: dict[str, Any]) -> None:
        t = self.tools()
        codec, kbps = _parse_format(body.get("format"))
        job["message"] = "Reading the song details…"
        tid = body.get("id")
        if tid is not None and str(tid) != "":
            if not re.fullmatch(r"\d+", str(tid)):
                raise ValueError("Invalid track id")
            track_id = str(tid)
        else:
            link = self.parse_deezer_link(str(body.get("url") or ""))
            if link["type"] != "track":
                raise ValueError("That is not a song link.")
            track_id = link["id"]

        meta = self._deezer_track_info(track_id)
        job["title"] = f"{meta.get('artist')} – {meta.get('title')}"
        target = self._library_path(meta, codec)
        if target.exists():
            return self._finish_saved(job, target, "your library", True)

        if body.get("allowYoutube"):
            out = self._track_from_youtube(t, job, meta, codec, kbps, Path(job["dir"]) / "yt")
            newly = self._move_into(out, target)
            return self._finish_saved(job, target, "YouTube match (not the original)", not newly)

        problem = self._deezer_problem(t, codec)
        if problem:
            job["state"] = "needs-choice"
            job["message"] = problem
            return
        if not meta.get("readable"):
            job["state"] = "needs-choice"
            job["message"] = "Deezer doesn’t offer this song for streaming in your country."
            return

        out_dir = Path(job["dir"]) / "deezer"
        job["message"] = "Downloading from Deezer…"
        job["progress"] = 10

        def _on_line(ln: str):
            if re.search(r"download|track|error", ln, re.I):
                job["message"] = "Deezer: " + ln[:140]

        _, out_text = self._rip_deezer(t, job, out_dir, codec, f"https://www.deezer.com/track/{meta['id']}", on_line=_on_line)
        if job.get("cancelled"):
            raise Cancelled()
        got = _audio_files(out_dir)
        if not got:
            job["state"] = "needs-choice"
            job["message"] = "Deezer didn’t deliver this song" + (f": {_last_lines(out_text)}" if out_text else ".")
            return
        job["progress"] = 90
        if codec == "mp3" and kbps != 320:
            job["message"] = f"Converting to MP3 {kbps} kbps…"
        res = self._accept_deezer_file(t, job, got[0], target, codec, kbps, out_dir)
        if res.get("problem"):
            job["state"] = "needs-choice"
            job["message"] = res["problem"]
            return
        self._finish_saved(job, target, res["source"], not res.get("newly_saved", True))

    def _job_album(self, job: dict[str, Any], body: dict[str, Any]) -> None:
        t = self.tools()
        codec, kbps = _parse_format(body.get("format"))
        aid = str(body.get("id") or "").strip()
        if not aid and body.get("url"):
            link = self.parse_deezer_link(str(body["url"]))
            if link["type"] != "album":
                raise ValueError("That is not an album link.")
            aid = link["id"]
        if not re.fullmatch(r"\d+", aid):
            raise ValueError("Invalid album id")

        job["message"] = "Reading the album…"
        album = _deezer_api(f"/album/{aid}")
        tracks_raw = (_deezer_api(f"/album/{aid}/tracks?limit=500")).get("data") or []
        if not tracks_raw:
            raise ValueError("This album has no songs on Deezer.")
        discs = max([1] + [int(tr.get("disk_number") or 1) for tr in tracks_raw])
        album_artist = (album.get("artist") or {}).get("name")
        job["title"] = f"{album_artist} – {album.get('title')}"

        tracks = []
        for idx, tr in enumerate(tracks_raw):
            meta = {
                "id": tr.get("id"),
                "title": tr.get("title"),
                "artist": (tr.get("artist") or {}).get("name") or album_artist,
                "albumArtist": album_artist,
                "album": album.get("title"),
                "cover": album.get("cover_xl") or album.get("cover_big"),
                "duration": tr.get("duration"),
                "position": tr.get("track_position") or (idx + 1),
                "disc": int(tr.get("disk_number") or 1),
                "discs": discs,
                "date": album.get("release_date"),
                "isrc": tr.get("isrc"),
                "readable": tr.get("readable") is not False,
            }
            tracks.append({"meta": meta, "target": self._library_path(meta, codec)})

        album_dir = tracks[0]["target"].parent
        job["openDir"] = str(album_dir)

        def _finish(sources: list[str], missing: list[str], newly_saved_paths: list[str]):
            have = sum(1 for x in tracks if x["target"].exists())
            job["savedTo"] = str(album_dir)
            job["progress"] = 100
            job["state"] = "done"
            job["missing"] = len(missing)
            job["source"] = ", ".join(dict.fromkeys(sources)) or "your library"
            job["saved_rel"] = newly_saved_paths
            if have == len(tracks) and not sources:
                job["message"] = f"Already in your library ({have} songs)"
            else:
                tail = ""
                if missing:
                    tail = f" · not available: {', '.join(missing[:5])}{'…' if len(missing) > 5 else ''}"
                job["message"] = f"Saved {have} of {len(tracks)} songs{tail}"
            if newly_saved_paths:
                self.queue_for_phone_sync(newly_saved_paths)

        todo = [x for x in tracks if not x["target"].exists()]
        if not todo:
            return _finish([], [], [])

        sources: list[str] = []
        newly_saved: list[str] = []
        if body.get("allowYoutube"):
            missing: list[str] = []
            for idx, item in enumerate(todo):
                meta = item["meta"]
                job["message"] = f"YouTube {idx + 1} of {len(todo)}: {meta['title']}"
                try:
                    out = self._track_from_youtube(t, job, meta, codec, kbps, Path(job["dir"]) / f"yt{idx}")
                    if self._move_into(out, item["target"]):
                        newly_saved.append(str(item["target"].relative_to(self.music_dir)).replace("\\", "/"))
                    sources.append("YouTube match (not the original)")
                except Cancelled:
                    raise
                except Exception:
                    if job.get("cancelled"):
                        raise Cancelled()
                    missing.append(str(meta["title"]))
                job["progress"] = round(((idx + 1) / len(todo)) * 100)
            return _finish(sources, missing, newly_saved)

        problem = self._deezer_problem(t, codec)
        if problem:
            job["state"] = "needs-choice"
            job["message"] = problem
            return

        out_dir = Path(job["dir"]) / "deezer"
        job["message"] = f"Downloading {len(todo)} songs from Deezer…"
        job["progress"] = 5
        stop_poll = threading.Event()

        def _poll_count():
            while not stop_poll.wait(1.5):
                n = len(_audio_files(out_dir))
                job["progress"] = min(85, 5 + round((80 * n) / max(1, len(tracks))))
                job["message"] = f"Downloading from Deezer… {n} of {len(tracks)} songs"

        poller = threading.Thread(target=_poll_count, daemon=True)
        poller.start()
        try:
            _, out_text = self._rip_deezer(t, job, out_dir, codec, f"https://www.deezer.com/album/{aid}")
        finally:
            stop_poll.set()
        if job.get("cancelled"):
            raise Cancelled()
        files = _audio_files(out_dir)
        if not files:
            job["state"] = "needs-choice"
            job["message"] = "Deezer didn’t deliver this album" + (f": {_last_lines(out_text)}" if out_text else ".")
            return

        job["message"] = "Checking and saving the songs…"
        job["progress"] = 88
        norm = lambda s: re.sub(r"[^a-z0-9]+", "", str(s or "").lower())
        pending = list(todo)
        problems: list[str] = []
        for f in files:
            if job.get("cancelled"):
                raise Cancelled()
            tg = self._tags_of(t, f)
            num_raw = tg.get("track") or tg.get("tracknumber") or ""
            disc_raw = tg.get("disc") or tg.get("discnumber") or ""
            m_num = re.match(r"(\d+)", num_raw)
            m_disc = re.match(r"(\d+)", disc_raw)
            num = int(m_num.group(1)) if m_num else 0
            disc = int(m_disc.group(1)) if m_disc else 1
            match = None
            if tg.get("isrc"):
                match = next((x for x in pending if x["meta"].get("isrc") and tg["isrc"].upper() == str(x["meta"]["isrc"]).upper()), None)
            if not match and num:
                match = next((x for x in pending if x["meta"]["position"] == num and x["meta"]["disc"] == disc), None)
            if not match and tg.get("title"):
                match = next((x for x in pending if norm(tg["title"]) == norm(x["meta"]["title"])), None)
            if not match:
                continue
            res = self._accept_deezer_file(t, job, f, match["target"], codec, kbps, out_dir)
            if res.get("problem"):
                problems.append(str(match["meta"]["title"]))
                continue
            pending.remove(match)
            sources.append(res["source"])
            if res.get("newly_saved"):
                newly_saved.append(str(match["target"].relative_to(self.music_dir)).replace("\\", "/"))

        missing = [str(x["meta"]["title"]) for x in pending]
        if not sources:
            job["state"] = "needs-choice"
            job["message"] = "Deezer only has this album in a lower quality, not FLAC." if problems else "None of the album’s songs could be saved."
            return
        _finish(sources, missing, newly_saved)

    def _job_youtube(self, job: dict[str, Any], body: dict[str, Any]) -> None:
        t = self.tools()
        codec, kbps = _parse_format(body.get("format"))
        url = str(body.get("url") or "").strip()
        if not YOUTUBE_URL_RE.match(url):
            raise ValueError("That is not a YouTube link")
        job["message"] = "Reading the video…"
        out_dir = Path(job["dir"]) / "yt"
        out_dir.mkdir(parents=True, exist_ok=True)
        _, out_text = _run_cmd(
            [
                *self._ytdlp_base(t), "-x", *self._yt_quality(codec, kbps),
                "--embed-metadata", "--embed-thumbnail", "--convert-thumbnails", "jpg",
                "-o", str(out_dir / "%(title).150B.%(ext)s"), url,
            ],
            on_line=self._progress_cb(job, 0, 95),
            job=job,
        )
        if job.get("cancelled"):
            raise Cancelled()
        got = _audio_files(out_dir)
        if not got:
            err_lines = [ln for ln in out_text.splitlines() if "ERROR" in ln]
            detail = (err_lines[-1] if err_lines else _last_lines(out_text))[:300]
            raise RuntimeError(f"Conversion failed: {detail}")
        target = self.music_dir / "YouTube" / f"{_clean_name(got[0].stem)}.{codec}"
        newly = self._move_into(got[0], target)
        src_label = "YouTube (FLAC of YouTube’s audio)" if codec == "flac" else f"YouTube (MP3 {kbps or 320} kbps)"
        self._finish_saved(job, target, src_label, not newly)


MUSIC_MANAGER = MusicManager()


def on_phone_online() -> None:
    """Called on phone heartbeat/poll to flush any pending auto-sync files in the background."""
    MUSIC_MANAGER.on_phone_online()


# ---------------------------------------------------------------- HTTP handlers for serve/server.py
def handle_get(h, path: str) -> bool:
    if path == MUSIC_STREAM_PATH:
        if not h._authorized():
            return True
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query)
        rel = (qs.get("file") or qs.get("path") or [""])[0]
        target = MUSIC_MANAGER.resolve_music_path(rel)
        if not target or not target.is_file():
            h._json(404, {"error": {"message": "music file not found"}})
            return True
        h._send_file_download(target)
        return True

    if not path.startswith("/api/music/"):
        return False
    if not h._authorized():
        return True

    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query)
    try:
        if path == "/api/music/status":
            refresh = "refresh" in qs and (qs["refresh"][0] not in ("0", "false", ""))
            h._json(200, MUSIC_MANAGER.public_status(refresh=refresh))
            return True
        if path == "/api/music/jobs":
            h._json(200, {"jobs": MUSIC_MANAGER.list_jobs()})
            return True
        m = re.fullmatch(r"/api/music/jobs/([\w-]+)", path)
        if m:
            job = MUSIC_MANAGER.get_job(m.group(1))
            if job is None:
                h._json(404, {"error": {"message": "job not found"}})
            else:
                h._json(200, job)
            return True
        if path == "/api/music/library":
            rel = (qs.get("path") or [""])[0]
            q = (qs.get("q") or [""])[0]
            h._json(200, MUSIC_MANAGER.list_library(rel_path=rel, query=q))
            return True
        if path == "/api/music/deezer/search":
            q = (qs.get("q") or [""])[0]
            kind = (qs.get("type") or ["track"])[0]
            limit = int((qs.get("limit") or ["25"])[0])
            h._json(200, MUSIC_MANAGER.deezer_search(q, kind=kind, limit=limit))
            return True
        if path == "/api/music/deezer/info":
            kind = (qs.get("type") or [""])[0]
            item_id = (qs.get("id") or [""])[0]
            sub = (qs.get("sub") or [""])[0]
            limit = int((qs.get("limit") or ["500"])[0])
            h._json(200, MUSIC_MANAGER.deezer_info(kind, item_id, sub=sub, limit=limit))
            return True
        h._json(404, {"error": {"message": "not found"}})
    except ValueError as e:
        h._json(400, {"error": {"message": str(e)}})
    except Exception as e:
        h._json(500, {"error": {"message": str(e)}})
    return True


def handle_post(h, path: str) -> bool:
    if not path.startswith("/api/music/"):
        return False
    if not h._authorized():
        return True
    if not h._own_page("music library actions can run"):
        return True
    try:
        req = json.loads(h._body() or b"{}")
    except ValueError:
        req = None
    if not isinstance(req, dict):
        h._json(400, {"error": {"message": "send a JSON object"}})
        return True

    try:
        if path == "/api/music/arl":
            arl = str(req.get("arl") or "").strip()
            if arl and not ARL_RE.match(arl):
                h._json(400, {"error": {"message": "That doesn’t look like an ARL (it is a long string of letters and numbers)."}})
                return True
            MUSIC_MANAGER.write_rip_config(arl)
            MUSIC_MANAGER.check_account()
            h._json(200, MUSIC_MANAGER.public_status(refresh=False))
            return True
        if path == "/api/music/settings":
            MUSIC_MANAGER.update_settings(req)
            h._json(200, MUSIC_MANAGER.public_status(refresh=False))
            return True
        if path == "/api/music/tools/update":
            lines = MUSIC_MANAGER.update_tools()
            h._json(200, {"lines": lines, "status": MUSIC_MANAGER.public_status(refresh=False)})
            return True
        if path == "/api/music/deezer/resolve":
            h._json(200, MUSIC_MANAGER.parse_deezer_link(str(req.get("url") or "")))
            return True
        if path == "/api/music/jobs":
            h._json(202, MUSIC_MANAGER.start_job(req))
            return True
        m = re.fullmatch(r"/api/music/jobs/([\w-]+)/(cancel|open)", path)
        if m:
            jid, action = m.group(1), m.group(2)
            if action == "cancel":
                job = MUSIC_MANAGER.cancel_job(jid)
                if job is None:
                    h._json(404, {"error": {"message": "job not found"}})
                else:
                    h._json(200, job)
                return True
            if not MUSIC_MANAGER.open_job_folder(jid):
                h._json(404, {"error": {"message": "folder not found"}})
            else:
                h._json(200, {"ok": True})
            return True
        if path == "/api/music/library/delete":
            h._json(200, MUSIC_MANAGER.trash_library_item(str(req.get("path") or "")))
            return True
        if path == "/api/music/library/play":
            h._json(200, MUSIC_MANAGER.play_in_strawberry(str(req.get("path") or ""), append=bool(req.get("append"))))
            return True
        if path == "/api/music/library/sync":
            res = MUSIC_MANAGER.sync_to_phone(
                rel_path=str(req.get("path") or ""),
                pending_only=bool(req.get("pending_only")),
                all_missing=bool(req.get("all_missing")),
                overwrite=bool(req.get("overwrite")),
            )
            h._json(200, res)
            return True
        h._json(404, {"error": {"message": "not found"}})
    except ValueError as e:
        h._json(400, {"error": {"message": str(e)}})
    except Exception as e:
        h._json(500, {"error": {"message": str(e)}})
    return True
