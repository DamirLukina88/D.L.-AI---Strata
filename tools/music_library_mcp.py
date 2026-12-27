#!/usr/bin/env python3
"""music_library_mcp.py - Ray MCP server for the ~/Music library and Strawberry Music Player (PC).

Strictly separate from `pc_music` (YouTube Music in Brave, PC) and `phone` (Poweramp / Ray Music Player on the
smartphone).  The FLAC downloader (Deezer, YouTube), the phone sync and Deezer playback were removed 2026-12-27.

Playback priority ladder (unless the user explicitly names a player/source):
  PC:    1. strawberry_play (local ~/Music library) -> 2. pc_play_music (YouTube Music)
  Phone: 1. phone_poweramp_play (local /sdcard/Music) -> 2. phone_play_music (YouTube Music)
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


MUSIC_DIR = Path(os.environ.get("MUSIC_DIR") or (Path.home() / "Music")).expanduser().resolve()
STRAWBERRY_DB = Path(
    os.environ.get("STRAWBERRY_DB") or (Path.home() / ".local" / "share" / "strawberry" / "strawberry" / "strawberry.db")
).expanduser()

TOOLS_DEFINITIONS: List[Dict[str, Any]] = [
    # ---- ~/Music library
    {
        "name": "music_library_browse",
        "description": "Browse or search the local music files in ~/Music (FLAC/MP3 artists, albums, songs).",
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
        "description": "Move a music file or album folder from ~/Music to the Music trash (restorable from the file manager for 30 days). Requires user approval outside YOLO mode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path under ~/Music to move to .trash/."},
            },
            "required": ["path"],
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
        "description": "Tier 1 (DEFAULT) PC music player: launch Strawberry if needed and play local music from ~/Music or Strawberry's library by query, file/folder path, or playlist name. If nothing matches locally, returns NOT_FOUND_LOCALLY so you can fall back to pc_play_music (Tier 2, YouTube Music).",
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
]


# ---------------------------------------------------------------- HTTP client to strata-server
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
def _music_path(rel: str, *, allow_root: bool = False) -> Optional[Path]:
    """`rel` inside ~/Music, or None (hidden parts such as .trash, '..', NUL, or the root itself unless allowed)."""
    raw = str(rel or "").strip().replace("\\", "/").lstrip("/")
    if not raw:
        return MUSIC_DIR if allow_root else None
    if "\x00" in raw or any(part == ".." or part.startswith(".") for part in Path(raw).parts):
        return None
    try:
        target = (MUSIC_DIR / raw).resolve()
        target.relative_to(MUSIC_DIR)
    except (OSError, ValueError):
        return None
    return None if (target == MUSIC_DIR and not allow_root) else target


def _rel(p: Path) -> str:
    return str(p.relative_to(MUSIC_DIR)).replace("\\", "/")


def _hidden(p: Path) -> bool:
    return any(part.startswith(".") for part in p.relative_to(MUSIC_DIR).parts)


def tool_music_library_browse(args: Dict[str, Any]) -> str:
    """~/Music read here, on the PC (the server's music downloader and its library endpoints went 2026-12-27)."""
    rel = str(args.get("path") or "").strip()
    q = str(args.get("query") or "").strip().lower()
    base = _music_path(rel, allow_root=True)
    if base is None or not base.is_dir():
        return f"Error: no folder '{rel}' in ~/Music."
    items: List[Dict[str, Any]] = []
    try:
        if q:
            for p in sorted(base.rglob("*")):
                if _hidden(p) or (p.is_file() and p.suffix.lower() not in AUDIO_EXTS) or q not in _rel(p).lower():
                    continue
                items.append({"path": _rel(p), "is_dir": p.is_dir(), "size": 0 if p.is_dir() else p.stat().st_size})
                if len(items) >= 300:
                    break
        else:
            for p in sorted(base.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                if p.name.startswith(".") or (p.is_file() and p.suffix.lower() not in AUDIO_EXTS):
                    continue
                tracks = sum(1 for c in p.rglob("*") if c.is_file() and c.suffix.lower() in AUDIO_EXTS
                             and not _hidden(c)) if p.is_dir() else 0
                items.append({"path": _rel(p), "is_dir": p.is_dir(), "tracks": tracks,
                              "size": 0 if p.is_dir() else p.stat().st_size})
    except OSError as e:
        return f"Error: could not read ~/Music ({e})."
    where = f"~/Music/{_rel(base)}" if base != MUSIC_DIR else "~/Music"
    if not items:
        return f"No local music found in {where}" + (f" matching '{q}'." if q else ".")
    lines = [f"Local music library ({where}, {len(items)} items):"]
    for it in items[:40]:
        if it["is_dir"]:
            lines.append(f"- [DIR]  {it['path']}/" + (f" ({it['tracks']} audio files)" if "tracks" in it else ""))
        else:
            lines.append(f"- [FILE] {it['path']} ({it['size'] / (1024 * 1024):.1f} MB)")
    if len(items) > 40:
        lines.append(f"... and {len(items) - 40} more items.")
    return "\n".join(lines)


def tool_music_library_delete(args: Dict[str, Any]) -> str:
    """To ~/Music/.trash in the file manager's format (tools/dl_files.py): restorable there, removed after 30 days."""
    rel = str(args.get("path") or "").strip()
    if not rel:
        return "Error: 'path' is required."
    target = _music_path(rel)
    if target is None or not target.exists():
        return f"Error: '{rel}' is not in ~/Music."
    import dl_files
    res = dl_files.trash(MUSIC_DIR, [_rel(target)])
    if not res["done"]:
        return "Error: " + ((res["errors"] or [{}])[0].get("error") or "could not move it to the trash")
    return f"Moved '{_rel(target)}' to the Music trash (restorable from the file manager for 30 days)."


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
                "Fall back to pc_play_music (Tier 2, YouTube Music)."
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


RUN = {
    "music_library_browse": tool_music_library_browse,
    "music_library_delete": tool_music_library_delete,
    "strawberry_status": tool_strawberry_status,
    "strawberry_search": tool_strawberry_search,
    "strawberry_play": tool_strawberry_play,
    "strawberry_control": tool_strawberry_control,
    "strawberry_playlist": tool_strawberry_playlist,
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
