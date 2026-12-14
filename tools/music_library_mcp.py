#!/usr/bin/env python3
"""music_library_mcp.py - Ray MCP server for the inbuilt Local FLAC Downloader, ~/Music library,
Strawberry Music Player (PC), and Deezer Desktop (PC Tier-2 playback fallback).

Strictly separate from `pc_music` (YouTube Music in Brave, Tier 3 PC) and `phone` (Poweramp /
Phone Deezer / Ray Music Player on the smartphone).

Playback priority ladder (unless the user explicitly names a player/source):
  PC:    1. strawberry_play (local ~/Music library) -> 2. pc_deezer_play (Deezer desktop) -> 3. pc_play_music (YouTube Music)
  Phone: 1. phone_poweramp_play (local /sdcard/Music) -> 2. phone_deezer_play (Deezer app) -> 3. phone_play_music (YouTube Music)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

AUDIO_EXTS = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac"}
SHORT_ANSWER = "Say only that sentence to the user, word for word: no greeting, no comment, no offer."


def _load_secrets() -> None:
    p = Path.home() / ".config" / "dl-ai" / "secrets.env"
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


_load_secrets()

SERVER_PORT = int(os.environ.get("STRATA_PORT", "8080"))
SERVER_BASE = os.environ.get("STRATA_URL", f"http://127.0.0.1:{SERVER_PORT}").rstrip("/")
MUSIC_DIR = Path(os.environ.get("MUSIC_DIR") or (Path.home() / "Music")).expanduser().resolve()
STRAWBERRY_DB = Path(
    os.environ.get("STRAWBERRY_DB") or (Path.home() / ".local" / "share" / "strawberry" / "strawberry" / "strawberry.db")
).expanduser()

TOOLS_DEFINITIONS: List[Dict[str, Any]] = [
    # ---- Inbuilt FLAC Downloader & ~/Music Library
    {
        "name": "music_search_deezer",
        "description": "Search the Deezer catalog for songs, albums, or artists (or resolve a pasted Deezer link) in Ray's inbuilt FLAC Downloader. Use this before music_download_deezer, or to find Deezer IDs. Does NOT play YouTube Music.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search text (song, album, artist) or a Deezer URL."},
                "type": {"type": "string", "enum": ["track", "album", "artist"], "default": "track", "description": "What to search for."},
                "limit": {"type": "integer", "default": 10, "description": "Max results (1-25)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "music_download_deezer",
        "description": "Download a song or full album from Deezer in original lossless FLAC (or MP3 320) into ~/Music via Ray's inbuilt Music app. Auto-syncs to the phone (/sdcard/Music) when online. Never overwrites existing files. Never falls back to YouTube unless allow_youtube=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["deezer", "album"], "default": "deezer", "description": "'deezer' for one song, 'album' for a full album."},
                "id": {"type": "string", "description": "Deezer track or album ID (from music_search_deezer)."},
                "url": {"type": "string", "description": "Deezer song or album link (optional alternative to id)."},
                "format": {"type": "string", "enum": ["flac", "mp3-320"], "default": "flac", "description": "Audio format (default: flac)."},
                "allow_youtube": {"type": "boolean", "default": False, "description": "Only set true if the user explicitly agreed to a YouTube fallback."},
                "wait": {"type": "boolean", "default": True, "description": "Wait for a single-song download to finish (default true; albums return immediately after starting unless wait=true)."},
            },
        },
    },
    {
        "name": "music_download_youtube",
        "description": "Download and convert a single YouTube video URL to FLAC or MP3 into ~/Music/YouTube via Ray's inbuilt Music app (auto-syncs to phone when online). This downloads a file; to stream YouTube Music use pc_play_music or phone_play_music.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Single YouTube video URL."},
                "format": {"type": "string", "enum": ["flac", "mp3-320", "mp3-256", "mp3-192", "mp3-128"], "default": "flac"},
                "wait": {"type": "boolean", "default": True, "description": "Wait up to 90s for conversion to finish."},
            },
            "required": ["url"],
        },
    },
    {
        "name": "music_job_status",
        "description": "Check status of Ray's inbuilt FLAC Downloader (Deezer account/FLAC plan, tools, active/recent download jobs, pending phone sync) or cancel a running download job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "list", "get", "cancel"], "default": "list"},
                "job_id": {"type": "string", "description": "Job ID for action='get' or 'cancel'."},
            },
        },
    },
    {
        "name": "music_library_browse",
        "description": "Browse or search downloaded local music files in ~/Music (FLAC/MP3 artists, albums, songs) and see pending phone sync count.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "", "description": "Subfolder relative to ~/Music (empty for root)."},
                "query": {"type": "string", "default": "", "description": "Optional search substring across ~/Music."},
            },
        },
    },
    {
        "name": "music_library_delete",
        "description": "Soft-delete a music file or album folder from ~/Music into ~/Music/.trash/. Requires user approval outside YOLO mode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path under ~/Music to move to .trash/."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "music_sync_phone",
        "description": "Sync music between PC ~/Music and the smartphone's /sdcard/Music folder (Poweramp). With no path / pending_only / all_missing it runs a TWO-WAY sync: songs only on one side are copied to the other, a song deleted on one side goes to the other side's trash (kept 30 days), and a song that differs keeps the side that changed (else the bigger file). The first two-way sync and any run that would trash many songs only report what they would do until called again with confirm=true: show the user that report and ask before confirming. path / pending_only / all_missing push one-way from the PC instead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "", "description": "Specific relative file or album folder under ~/Music to push."},
                "pending_only": {"type": "boolean", "default": False, "description": "Flush only the queued auto-sync items."},
                "all_missing": {"type": "boolean", "default": False, "description": "Diff ~/Music against phone /sdcard/Music and push all missing tracks."},
                "overwrite": {"type": "boolean", "default": False, "description": "Overwrite existing files on the phone."},
                "dry_run": {"type": "boolean", "default": False, "description": "Two-way: only report what would change."},
                "confirm": {"type": "boolean", "default": False, "description": "Two-way: run the first sync or held deletions the user approved."},
            },
        },
    },
    # ---- Strawberry Music Player (PC Tier 1 Default)
    {
        "name": "strawberry_status",
        "description": "Get Strawberry Music Player status on the PC: whether it is running, playback state (Playing/Paused/Stopped), current track/artist/album, position/duration, volume, shuffle, and repeat.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "strawberry_search",
        "description": "Search the PC's local music collection in Strawberry (SQLite library + ~/Music fallback) by song title, artist, album, or playlist name. Always check here FIRST (Tier 1) when asked to play music on the PC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Song, artist, or album to find locally."},
                "limit": {"type": "integer", "default": 15},
            },
            "required": ["query"],
        },
    },
    {
        "name": "strawberry_play",
        "description": "Tier 1 (DEFAULT) PC music player: launch Strawberry if needed and play local music from ~/Music or Strawberry's library by query, file/folder path, or playlist name. If nothing matches locally, returns NOT_FOUND_LOCALLY so you can fall back to pc_deezer_play (Tier 2) and then pc_play_music (Tier 3).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Song, album, or artist name to find and play locally."},
                "path": {"type": "string", "description": "Specific file or folder path (absolute or relative to ~/Music)."},
                "playlist": {"type": "string", "description": "Saved Strawberry playlist name to play."},
                "append": {"type": "boolean", "default": False, "description": "Append to current queue instead of replacing it."},
            },
        },
    },
    {
        "name": "strawberry_control",
        "description": "Control Strawberry Music Player on the PC: play, pause, play_pause, stop, stop_after_current, next, previous, seek_to (seconds), seek_by (delta seconds), volume (0-100), shuffle (true/false), repeat (none/track/playlist), or quit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["play", "pause", "play_pause", "stop", "stop_after_current", "next", "previous",
                             "seek_to", "seek_by", "volume", "shuffle", "repeat", "quit"],
                },
                "value": {"type": "string", "description": "Optional value: seconds for seek_to/seek_by, 0-100 for volume, true/false for shuffle, none/track/playlist for repeat."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "strawberry_playlist",
        "description": "Manage Strawberry playlists and collection on the PC: list saved playlists, create a new playlist from files/query, append files to current playlist, play a named playlist, or trigger a library rescan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "append", "play", "rescan"]},
                "name": {"type": "string", "description": "Playlist name for create or play."},
                "query": {"type": "string", "description": "Optional search query to gather matching local tracks."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional list of file/folder paths under ~/Music."},
            },
            "required": ["action"],
        },
    },
    # ---- PC Deezer Desktop (Tier 2 Fallback)
    {
        "name": "pc_deezer_play",
        "description": "Tier 2 PC playback fallback: search Deezer and stream a song, album, or artist in the Deezer desktop app on the PC (deezer-desktop via deezer://). Use when strawberry_play reports NOT_FOUND_LOCALLY or when the user explicitly asks to play on Deezer on the PC. If Deezer cannot play it, fall back to pc_play_music (YouTube Music, Tier 3).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Song, album, or artist to play in Deezer desktop."},
                "type": {"type": "string", "enum": ["track", "album", "artist"], "default": "track"},
                "url": {"type": "string", "description": "Optional direct deezer.com or deezer:// link."},
            },
        },
    },
]


# ---------------------------------------------------------------- HTTP client to strata-server
def _api_headers(json_body: bool = False) -> Dict[str, str]:
    h = {"User-Agent": "RayMusicLibraryMCP/1.0"}
    if json_body:
        h["Content-Type"] = "application/json"
    key = os.environ.get("STRATA_API_KEY", "")
    if key:
        h["Authorization"] = f"Bearer {key}"
        h["x-api-key"] = key
    return h


def _server_req(path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 30.0) -> Dict[str, Any]:
    url = SERVER_BASE + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=_api_headers(payload is not None), method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(raw).get("error")
            msg = err.get("message") if isinstance(err, dict) else str(err or raw)
        except ValueError:
            msg = raw or f"HTTP {e.code}"
        raise RuntimeError(msg) from e
    except Exception as e:
        raise RuntimeError(f"Could not reach Ray music backend at {SERVER_BASE}: {e}") from e


# ---------------------------------------------------------------- MPRIS2 & Strawberry helpers
def _gdbus(args: List[str], timeout: float = 3.0) -> Optional[str]:
    try:
        r = subprocess.run(["gdbus", "call", "--session"] + args, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _mpris_players() -> List[str]:
    try:
        r = subprocess.run(["busctl", "--user", "list", "--no-legend"], capture_output=True, text=True, timeout=3.0)
        return [ln.split()[0] for ln in r.stdout.splitlines() if ln.startswith("org.mpris.MediaPlayer2.")]
    except (OSError, subprocess.SubprocessError):
        return []


def _strawberry_bus() -> Optional[str]:
    for p in _mpris_players():
        if "strawberry" in p.lower():
            return p
    return None


def _mpris_prop(bus: str, prop: str, iface: str = "org.mpris.MediaPlayer2.Player") -> str:
    return _gdbus(["-d", bus, "-o", "/org/mpris/MediaPlayer2", "-m", "org.freedesktop.DBus.Properties.Get", iface, prop]) or ""


def _mpris_set(bus: str, prop: str, variant: str, iface: str = "org.mpris.MediaPlayer2.Player") -> bool:
    return _gdbus(["-d", bus, "-o", "/org/mpris/MediaPlayer2", "-m", "org.freedesktop.DBus.Properties.Set", iface, prop, variant]) is not None


def _mpris_call(bus: str, method: str, extra: Optional[List[str]] = None, iface: str = "org.mpris.MediaPlayer2.Player") -> bool:
    return _gdbus(["-d", bus, "-o", "/org/mpris/MediaPlayer2", "-m", f"{iface}.{method}"] + (extra or [])) is not None


def _extract_meta(raw: str, key: str) -> str:
    i = raw.find(f"'{key}': <")
    if i < 0:
        return ""
    rest = raw[i + len(key) + 5 :]
    if rest.startswith("["):
        rest = rest[1:]
    q = rest[0] if rest[:1] in ("'", '"') else ""
    if q and q in rest[1:]:
        return rest[1 : rest.index(q, 1)]
    m = re.match(r"(?:int64|uint64|int32|double)?\s*([0-9.-]+)", rest)
    return m.group(1) if m else ""


def _spawn_scoped(cmd: List[str], unit_prefix: str) -> None:
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        raise RuntimeError("No display (WAYLAND_DISPLAY/DISPLAY) available; check env_inherit in mcp.json.")
    scope = (
        ["systemd-run", "--user", "--scope", "--quiet", "--unit", f"{unit_prefix}-{os.getpid()}-{int(time.time()*1000)%10000}"]
        if shutil.which("systemd-run")
        else []
    )
    subprocess.Popen(
        scope + cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _file_url_to_path(url: str) -> str:
    if url.startswith("file://"):
        return urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    return url


def _strawberry_db_search(query: str, limit: int = 15) -> List[Dict[str, Any]]:
    q = query.strip()
    if not q or not STRAWBERRY_DB.is_file():
        return []
    tokens = [t for t in re.split(r"\s+", q.lower()) if t]
    if not tokens:
        return []
    results: List[Dict[str, Any]] = []
    try:
        conn = sqlite3.connect(f"file:{STRAWBERRY_DB}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        try:
            where = " AND ".join(
                "(LOWER(COALESCE(title,'') || ' ' || COALESCE(artist,'') || ' ' || COALESCE(albumartist,'') || ' ' || COALESCE(album,'') || ' ' || COALESCE(url,'')) LIKE ?)"
                for _ in tokens
            )
            params = [f"%{tok}%" for tok in tokens]
            sql = (
                "SELECT title, artist, albumartist, album, track, disc, length, samplerate, bitdepth, bitrate, url "
                f"FROM songs WHERE COALESCE(unavailable, 0) = 0 AND {where} "
                "ORDER BY artist, album, disc, track, title LIMIT ?"
            )
            for row in conn.execute(sql, [*params, max(1, min(limit, 50))]):
                path = _file_url_to_path(str(row["url"] or ""))
                if path and Path(path).is_file():
                    results.append({
                        "title": row["title"] or Path(path).stem,
                        "artist": row["artist"] or row["albumartist"] or "",
                        "album": row["album"] or "",
                        "track": row["track"],
                        "path": path,
                        "samplerate": row["samplerate"],
                        "bitdepth": row["bitdepth"],
                        "source": "strawberry_db",
                    })
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    return results


def _fs_music_search(query: str, limit: int = 15) -> List[Dict[str, Any]]:
    tokens = [t for t in re.split(r"\s+", query.strip().lower()) if t]
    if not tokens or not MUSIC_DIR.is_dir():
        return []
    hits: List[Dict[str, Any]] = []
    for p in sorted(MUSIC_DIR.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXTS:
            continue
        rel = str(p.relative_to(MUSIC_DIR)).replace("\\", "/")
        if any(part.startswith(".") for part in Path(rel).parts):
            continue
        low = rel.lower()
        if all(tok in low for tok in tokens):
            hits.append({
                "title": p.stem,
                "artist": p.parent.parent.name if p.parent.parent != MUSIC_DIR else "",
                "album": p.parent.name if p.parent != MUSIC_DIR else "",
                "path": str(p),
                "source": "music_dir",
            })
            if len(hits) >= limit:
                break
    return hits


def _find_local_tracks(query: str, limit: int = 15) -> List[Dict[str, Any]]:
    hits = _strawberry_db_search(query, limit=limit)
    seen = {h["path"] for h in hits}
    if len(hits) < limit:
        for h in _fs_music_search(query, limit=limit):
            if h["path"] not in seen:
                hits.append(h)
                seen.add(h["path"])
            if len(hits) >= limit:
                break
    return hits


def _resolve_local_paths(raw_path: str) -> List[str]:
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = MUSIC_DIR / raw_path.lstrip("/")
    p = p.resolve()
    if not p.exists():
        return []
    if p.is_dir():
        return [str(f) for f in sorted(p.rglob("*")) if f.is_file() and f.suffix.lower() in AUDIO_EXTS]
    return [str(p)] if p.suffix.lower() in AUDIO_EXTS else []


def _wait_strawberry(timeout_s: float = 10.0) -> Optional[str]:
    end = time.time() + timeout_s
    while time.time() < end:
        bus = _strawberry_bus()
        if bus:
            return bus
        time.sleep(0.3)
    return None


# ---------------------------------------------------------------- tool implementations
def tool_music_search_deezer(args: Dict[str, Any]) -> str:
    q = str(args.get("query") or "").strip()
    kind = str(args.get("type") or "track").strip().lower()
    limit = max(1, min(int(args.get("limit") or 10), 25))
    if not q:
        return "Error: 'query' is required."
    if re.match(r"^https?://", q, re.I):
        link = _server_req("/api/music/deezer/resolve", {"url": q})
        info = _server_req(f"/api/music/deezer/info?type={urllib.parse.quote(link['type'])}&id={urllib.parse.quote(link['id'])}")
        name = info.get("title") or info.get("name") or link["id"]
        artist = (info.get("artist") or {}).get("name") or ""
        return f"Resolved Deezer {link['type']} #{link['id']}: {name}" + (f" by {artist}" if artist else "")
    res = _server_req(f"/api/music/deezer/search?q={urllib.parse.quote(q)}&type={urllib.parse.quote(kind)}&limit={limit}")
    rows = res.get("data") or []
    if not rows:
        return f"No Deezer {kind}s found for '{q}'."
    lines = [f"Deezer {kind} results for '{q}':"]
    for r in rows[:limit]:
        if kind == "artist":
            lines.append(f"- [artist id={r.get('id')}] {r.get('name')} ({r.get('nb_album', 0)} releases)")
        elif kind == "album":
            lines.append(f"- [album id={r.get('id')}] {r.get('title')} — {(r.get('artist') or {}).get('name', '')} ({r.get('nb_tracks', '?')} tracks)")
        else:
            dur = int(r.get("duration") or 0)
            lines.append(
                f"- [track id={r.get('id')}] {r.get('title')} — {(r.get('artist') or {}).get('name', '')} "
                f"(album: {(r.get('album') or {}).get('title', '')}, {dur // 60}:{dur % 60:02d})"
            )
    return "\n".join(lines)


def tool_music_download_deezer(args: Dict[str, Any]) -> str:
    kind = str(args.get("kind") or "deezer").strip().lower()
    body: Dict[str, Any] = {
        "kind": kind,
        "format": str(args.get("format") or "flac"),
        "allowYoutube": bool(args.get("allow_youtube", False)),
    }
    if args.get("id"):
        body["id"] = str(args["id"]).strip()
    if args.get("url"):
        body["url"] = str(args["url"]).strip()
    if not body.get("id") and not body.get("url"):
        return "Error: provide 'id' (from music_search_deezer) or 'url'."
    job = _server_req("/api/music/jobs", body)
    wait = bool(args.get("wait", kind == "deezer"))
    if not wait:
        return f"Started {kind} download job {job['id']} ({job['state']}): {job['message']}"
    deadline = time.time() + (90.0 if kind == "deezer" else 240.0)
    while job.get("state") in ("queued", "working") and time.time() < deadline:
        time.sleep(1.0)
        job = _server_req(f"/api/music/jobs/{job['id']}")
    return _format_job(job)


def tool_music_download_youtube(args: Dict[str, Any]) -> str:
    url = str(args.get("url") or "").strip()
    if not url:
        return "Error: 'url' is required."
    body = {"kind": "youtube", "url": url, "format": str(args.get("format") or "flac")}
    job = _server_req("/api/music/jobs", body)
    if not bool(args.get("wait", True)):
        return f"Started YouTube conversion job {job['id']} ({job['state']}): {job['message']}"
    deadline = time.time() + 120.0
    while job.get("state") in ("queued", "working") and time.time() < deadline:
        time.sleep(1.0)
        job = _server_req(f"/api/music/jobs/{job['id']}")
    return _format_job(job)


def _format_job(job: Dict[str, Any]) -> str:
    st = job.get("state")
    title = f" ({job['title']})" if job.get("title") else ""
    if st == "done":
        extra = f" | missing: {job['missing']}" if job.get("missing") else ""
        return f"Download complete{title}: {job.get('message')} [{job.get('source')}] -> {job.get('savedTo')}{extra}"
    if st == "needs-choice":
        return (
            f"Original Deezer audio unavailable{title}: {job.get('message')}. "
            "Ask the user if they want to retry with allow_youtube=true (YouTube match, not original FLAC)."
        )
    if st in ("queued", "working"):
        return f"Job {job.get('id')}{title} still {st} ({job.get('progress')}%): {job.get('message')}"
    return f"Error: job {job.get('id')}{title} {st}: {job.get('message')}"


def tool_music_job_status(args: Dict[str, Any]) -> str:
    action = str(args.get("action") or "list").strip().lower()
    if action == "status":
        s = _server_req("/api/music/status")
        acc = s.get("account") or {}
        plan = "FLAC unlocked" if acc.get("lossless") else ("MP3 320 only" if acc.get("hq") else ("Not set" if not acc.get("set") else "Free/Invalid"))
        ph = s.get("phone") or {}
        return (
            f"Music app status:\n"
            f"- Deezer account: {plan} ({acc.get('offer') or 'n/a'})\n"
            f"- Tools: ffmpeg={'ok' if s.get('ffmpeg') else 'missing'}, yt-dlp={s.get('ytdlp') or 'missing'}, "
            f"streamrip={s.get('streamrip') or 'missing'}, strawberry={'ok' if s.get('strawberry') else 'missing'}\n"
            f"- Library: {s.get('music')}\n"
            f"- Phone auto-sync: {'on' if (s.get('settings') or {}).get('auto_sync_phone', True) else 'off'} "
            f"(phone {'online' if ph.get('connected') else 'offline'}, pending={ph.get('pending_sync', 0)})"
        )
    if action == "get":
        jid = str(args.get("job_id") or "").strip()
        if not jid:
            return "Error: 'job_id' is required for action='get'."
        return _format_job(_server_req(f"/api/music/jobs/{urllib.parse.quote(jid)}"))
    if action == "cancel":
        jid = str(args.get("job_id") or "").strip()
        if not jid:
            return "Error: 'job_id' is required for action='cancel'."
        job = _server_req(f"/api/music/jobs/{urllib.parse.quote(jid)}/cancel", {})
        return f"Cancelled job {jid}: {job.get('state')}."
    jobs = (_server_req("/api/music/jobs")).get("jobs") or []
    if not jobs:
        return "No recent music download jobs."
    return "\n".join(
        f"- {j['id'][:8]} [{j['kind']}] {j['state']} {j['progress']}% {j.get('title') or ''} — {j['message']}"
        for j in jobs[:15]
    )


def tool_music_library_browse(args: Dict[str, Any]) -> str:
    rel = str(args.get("path") or "").strip()
    q = str(args.get("query") or "").strip()
    res = _server_req(f"/api/music/library?path={urllib.parse.quote(rel)}&q={urllib.parse.quote(q)}")
    items = res.get("items") or []
    if not items:
        return f"No local music found in {res.get('root')}/{rel}" + (f" matching '{q}'." if q else ".")
    lines = [f"Local music library ({res.get('root')}/{res.get('path') or ''}, {len(items)} items, pending phone sync: {res.get('pending_sync', 0)}):"]
    for it in items[:40]:
        if it.get("is_dir"):
            lines.append(f"- [DIR]  {it['path']}/ ({it.get('tracks', 0)} audio files)")
        else:
            mb = (it.get("size") or 0) / (1024 * 1024)
            lines.append(f"- [FILE] {it['path']} ({mb:.1f} MB)")
    if len(items) > 40:
        lines.append(f"... and {len(items) - 40} more items.")
    return "\n".join(lines)


def tool_music_library_delete(args: Dict[str, Any]) -> str:
    rel = str(args.get("path") or "").strip()
    if not rel:
        return "Error: 'path' is required."
    res = _server_req("/api/music/library/delete", {"path": rel})
    return f"Moved '{res.get('deleted')}' to {res.get('trashed_to')}."


def _two_way_report(res: Dict[str, Any]) -> str:
    out = [str(res.get("message") or "Done.")]
    p = res.get("needs_confirm") or res.get("preview")
    if p:
        c = p.get("counts") or {}
        out.append(f"Plan: {c.get('push', 0)} to phone, {c.get('pull', 0)} to PC, {c.get('delete_pc', 0)} to the PC's "
                   f"trash, {c.get('delete_phone', 0)} to the phone's trash, {c.get('conflicts', 0)} different on both.")
        for key, label in (("pull", "to PC"), ("delete_pc", "PC trash"), ("delete_phone", "phone trash")):
            items = (p.get(key) or [])[:10]
            if items:
                out.append(f"{label}: " + "; ".join(items) + (" …" if len(p.get(key) or []) > 10 else ""))
    if res.get("needs_confirm"):
        out.append("Waiting for the user's OK: call again with confirm=true only after they agree.")
    return "\n".join(out)


def tool_music_sync_phone(args: Dict[str, Any]) -> str:
    payload = {
        "path": str(args.get("path") or "").strip(),
        "pending_only": bool(args.get("pending_only", False)),
        "all_missing": bool(args.get("all_missing", False)),
        "overwrite": bool(args.get("overwrite", False)),
    }
    if not payload["path"] and not payload["pending_only"] and not payload["all_missing"]:
        res = _server_req("/api/music/library/sync", {"two_way": True, "dry_run": bool(args.get("dry_run")),
                                                      "confirm": bool(args.get("confirm"))}, timeout=900.0)
        return _two_way_report(res)
    res = _server_req("/api/music/library/sync", payload, timeout=180.0)
    return str(res.get("message") or json.dumps(res))


# ---------------------------------------------------------------- Strawberry (PC Tier 1)
def tool_strawberry_status(args: Dict[str, Any]) -> str:
    bus = _strawberry_bus()
    if not bus:
        return "Strawberry is not currently running on the PC."
    status = "Playing" if "'Playing'" in _mpris_prop(bus, "PlaybackStatus") else ("Paused" if "'Paused'" in _mpris_prop(bus, "PlaybackStatus") else "Stopped")
    meta = _mpris_prop(bus, "Metadata")
    title = _extract_meta(meta, "xesam:title") or "unknown track"
    artist = _extract_meta(meta, "xesam:artist")
    album = _extract_meta(meta, "xesam:album")
    vol_raw = _mpris_prop(bus, "Volume")
    m_vol = re.search(r"([0-9.]+)", vol_raw)
    vol_pct = f"{round(float(m_vol.group(1)) * 100)}%" if m_vol else "?"
    shuf = "on" if "true" in _mpris_prop(bus, "Shuffle").lower() else "off"
    rep_m = re.search(r"'([^']+)'", _mpris_prop(bus, "LoopStatus"))
    rep = rep_m.group(1) if rep_m else "None"
    track_str = f"'{title}'" + (f" by {artist}" if artist else "") + (f" ({album})" if album else "")
    return f"Strawberry on PC: {status} — {track_str} | volume {vol_pct} | shuffle {shuf} | repeat {rep}."


def tool_strawberry_search(args: Dict[str, Any]) -> str:
    q = str(args.get("query") or "").strip()
    limit = max(1, min(int(args.get("limit") or 15), 50))
    if not q:
        return "Error: 'query' is required."
    hits = _find_local_tracks(q, limit=limit)
    if not hits:
        return f"NOT_FOUND_LOCALLY: No tracks matching '{q}' in Strawberry / ~/Music."
    lines = [f"Local tracks matching '{q}' ({len(hits)}):"]
    for h in hits:
        fmt = f" [{h['bitdepth']}b/{int(h['samplerate'])//1000}kHz]" if h.get("bitdepth") and int(h.get("bitdepth") or 0) > 0 and h.get("samplerate") else ""
        lines.append(f"- {h['artist']} – {h['title']} ({h['album']}){fmt} :: {h['path']}")
    return "\n".join(lines)


def tool_strawberry_play(args: Dict[str, Any]) -> str:
    binary = shutil.which("strawberry")
    if not binary:
        return "Error: Strawberry is not installed on this PC."
    playlist = str(args.get("playlist") or "").strip()
    raw_path = str(args.get("path") or "").strip()
    query = str(args.get("query") or "").strip()
    append = bool(args.get("append", False))

    if playlist:
        _spawn_scoped([binary, "--play-playlist", playlist], "ray-strawberry")
        _wait_strawberry(6.0)
        return f"Playing Strawberry playlist '{playlist}' on the PC. {SHORT_ANSWER}"

    files: List[str] = []
    label = ""
    if raw_path:
        files = _resolve_local_paths(raw_path)
        if not files:
            return f"NOT_FOUND_LOCALLY: No audio files at '{raw_path}'."
        label = Path(raw_path).name or raw_path
    elif query:
        hits = _find_local_tracks(query, limit=25)
        if not hits:
            return (
                f"NOT_FOUND_LOCALLY: '{query}' is not in ~/Music / Strawberry. "
                "Fall back to pc_deezer_play (Tier 2), and if Deezer cannot play it, pc_play_music (Tier 3 YouTube Music)."
            )
        files = [h["path"] for h in hits]
        first = hits[0]
        label = f"'{first['title']}' by {first['artist']}" if first.get("artist") else f"'{first['title']}'"
        if len(files) > 1:
            label += f" (+{len(files) - 1} matching tracks)"
    else:
        if not _strawberry_bus():
            _spawn_scoped([binary, "--play"], "ray-strawberry")
            _wait_strawberry(6.0)
        else:
            subprocess.Popen([binary, "--play"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"Playing in Strawberry on the PC. {SHORT_ANSWER}"

    flag = "--append" if append else "--load"
    _spawn_scoped([binary, flag, *files], "ray-strawberry")
    bus = _wait_strawberry(8.0)
    if not append:
        time.sleep(0.5)
        if bus:
            _mpris_call(bus, "Play")
        else:
            subprocess.Popen([binary, "--play"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    verb = "Queued" if append else "Playing"
    return f"{verb} {label} in Strawberry on the PC. {SHORT_ANSWER}"


def tool_strawberry_control(args: Dict[str, Any]) -> str:
    binary = shutil.which("strawberry")
    action = str(args.get("action") or "").strip().lower()
    val = str(args.get("value") or "").strip()
    bus = _strawberry_bus()
    if action == "quit":
        if not bus:
            return "Strawberry is already closed."
        _mpris_call(bus, "Quit", iface="org.mpris.MediaPlayer2")
        return "Closed Strawberry on the PC."
    if not bus:
        if action == "play" and binary:
            _spawn_scoped([binary, "--play"], "ray-strawberry")
            return f"Started Strawberry on the PC. {SHORT_ANSWER}"
        return "Strawberry is not running on the PC. Use strawberry_play to start local music."

    mpris_map = {"play": "Play", "pause": "Pause", "play_pause": "PlayPause", "stop": "Stop", "next": "Next", "previous": "Previous"}
    if action in mpris_map:
        _mpris_call(bus, mpris_map[action])
        return f"Strawberry: {action} on the PC. {SHORT_ANSWER}"
    if action == "stop_after_current" and binary:
        subprocess.run([binary, "--stop-after-current"], capture_output=True, timeout=5.0)
        return "Strawberry will stop after the current track."
    if action == "volume":
        try:
            pct = max(0, min(100, int(float(val))))
        except ValueError:
            return "Error: volume requires a number 0-100."
        _mpris_set(bus, "Volume", f"<double {pct / 100.0:.3f}>")
        return f"Strawberry volume set to {pct}%."
    if action == "shuffle":
        on = val.lower() in ("1", "true", "on", "yes")
        _mpris_set(bus, "Shuffle", f"<{'true' if on else 'false'}>")
        return f"Strawberry shuffle {'on' if on else 'off'}."
    if action == "repeat":
        mode = {"none": "None", "off": "None", "track": "Track", "song": "Track", "playlist": "Playlist", "all": "Playlist"}.get(val.lower())
        if not mode:
            return "Error: repeat value must be none, track, or playlist."
        _mpris_set(bus, "LoopStatus", f"<'{mode}'>")
        return f"Strawberry repeat set to {mode}."
    if action == "seek_to" and binary:
        try:
            sec = max(0, int(float(val)))
        except ValueError:
            return "Error: seek_to requires seconds."
        subprocess.run([binary, "--seek-to", str(sec)], capture_output=True, timeout=5.0)
        return f"Seeked Strawberry to {sec}s."
    if action == "seek_by" and binary:
        try:
            sec = int(float(val))
        except ValueError:
            return "Error: seek_by requires delta seconds."
        subprocess.run([binary, "--seek-by", str(sec)], capture_output=True, timeout=5.0)
        return f"Seeked Strawberry by {sec:+d}s."
    return f"Error: unsupported action '{action}'."


def tool_strawberry_playlist(args: Dict[str, Any]) -> str:
    binary = shutil.which("strawberry")
    action = str(args.get("action") or "list").strip().lower()
    name = str(args.get("name") or "").strip()
    query = str(args.get("query") or "").strip()
    paths_in = args.get("paths") or []

    if action == "list":
        if not STRAWBERRY_DB.is_file():
            return "No Strawberry database found yet."
        try:
            conn = sqlite3.connect(f"file:{STRAWBERRY_DB}?mode=ro", uri=True, timeout=2.0)
            try:
                rows = conn.execute("SELECT rowid, name, is_favorite FROM playlists ORDER BY ui_order, name").fetchall()
            finally:
                conn.close()
        except sqlite3.Error as e:
            return f"Error reading Strawberry playlists: {e}"
        if not rows:
            return "No playlists in Strawberry."
        return "Strawberry playlists:\n" + "\n".join(f"- {r[1]}" + (" ★" if r[2] else "") for r in rows)

    if action == "play":
        if not name:
            return "Error: 'name' is required to play a playlist."
        return tool_strawberry_play({"playlist": name})

    if action == "rescan":
        # Touching Strawberry's watched directory or restarting scan via D-Bus if running
        if not binary:
            return "Error: Strawberry is not installed."
        bus = _strawberry_bus()
        if not bus:
            _spawn_scoped([binary], "ray-strawberry")
            return "Launched Strawberry (it automatically scans ~/Music on startup)."
        return "Strawberry is running and monitors ~/Music automatically for new files."

    files: List[str] = []
    for p in paths_in:
        files.extend(_resolve_local_paths(str(p)))
    if query:
        files.extend(h["path"] for h in _find_local_tracks(query, limit=30))
    files = list(dict.fromkeys(files))
    if not files:
        return "Error: no matching local audio files found for the playlist."
    if not binary:
        return "Error: Strawberry is not installed."
    if action == "create":
        if not name:
            return "Error: 'name' is required for action='create'."
        _spawn_scoped([binary, "--create", name, *files], "ray-strawberry")
        return f"Created Strawberry playlist '{name}' with {len(files)} track(s)."
    if action == "append":
        _spawn_scoped([binary, "--append", *files], "ray-strawberry")
        return f"Appended {len(files)} track(s) to Strawberry's current playlist."
    return f"Error: unknown playlist action '{action}'."


# ---------------------------------------------------------------- PC Deezer Desktop (Tier 2)
def tool_pc_deezer_play(args: Dict[str, Any]) -> str:
    binary = shutil.which("deezer-desktop") or shutil.which("deezer")
    if not binary:
        return "Error: Deezer desktop app (deezer-desktop) is not installed on this PC. Fall back to pc_play_music (YouTube Music)."
    url = str(args.get("url") or "").strip()
    query = str(args.get("query") or "").strip()
    kind = str(args.get("type") or "track").strip().lower()
    said = "Playing in Deezer on the PC."

    if url:
        m = re.search(r"deezer\.com/(?:[a-z]{2}/)?(track|album|artist|playlist)/(\d+)", url, re.I)
        if m:
            deezer_uri = f"deezer://www.deezer.com/{m.group(1).lower()}/{m.group(2)}"
        elif url.lower().startswith("deezer://"):
            deezer_uri = url
        else:
            return "Error: not a valid Deezer link."
    elif query:
        try:
            res = _server_req(f"/api/music/deezer/search?q={urllib.parse.quote(query)}&type={urllib.parse.quote(kind)}&limit=5")
            rows = res.get("data") or []
        except Exception as e:
            return f"Error: Deezer search failed ({e}). Fall back to pc_play_music (YouTube Music)."
        if not rows:
            return f"Error: Deezer found no {kind} for '{query}'. Fall back to pc_play_music (YouTube Music)."
        top = rows[0]
        deezer_uri = f"deezer://www.deezer.com/{kind}/{top['id']}"
        title = top.get("title") or top.get("name") or query
        artist = (top.get("artist") or {}).get("name") or ""
        said = f"Playing '{title}'" + (f" by {artist}" if artist else "") + " in Deezer on the PC."
    else:
        deezer_uri = "deezer://www.deezer.com/"

    try:
        _spawn_scoped([binary, deezer_uri], "ray-deezer-desktop")
    except Exception as e:
        return f"Error launching Deezer desktop ({e}). Fall back to pc_play_music (YouTube Music)."
    return f"{said} {SHORT_ANSWER}"


RUN = {
    "music_search_deezer": tool_music_search_deezer,
    "music_download_deezer": tool_music_download_deezer,
    "music_download_youtube": tool_music_download_youtube,
    "music_job_status": tool_music_job_status,
    "music_library_browse": tool_music_library_browse,
    "music_library_delete": tool_music_library_delete,
    "music_sync_phone": tool_music_sync_phone,
    "strawberry_status": tool_strawberry_status,
    "strawberry_search": tool_strawberry_search,
    "strawberry_play": tool_strawberry_play,
    "strawberry_control": tool_strawberry_control,
    "strawberry_playlist": tool_strawberry_playlist,
    "pc_deezer_play": tool_pc_deezer_play,
}


def handle(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    mid, method = req.get("id"), req.get("method")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "ray-music-library-mcp", "version": "1.0.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS_DEFINITIONS}}
    if method == "tools/call":
        params = req.get("params") or {}
        name = params.get("name", "")
        fn = RUN.get(name)
        try:
            text = fn(params.get("arguments") or {}) if fn else f"Unknown tool: '{name}'"
        except Exception as e:
            text = f"Error: {e}"
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "isError": text.startswith(("Error", "Unknown")),
                "content": [{"type": "text", "text": text}],
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method '{method}' not found"}}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        res = handle(req)
        if res is not None:
            sys.stdout.write(json.dumps(res) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
