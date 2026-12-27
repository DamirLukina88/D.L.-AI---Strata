"""Unit tests for tools/music_library_mcp.py and MCP disambiguation against pc_music and phone."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import music_library_mcp as ml  # noqa: E402
import pc_music_mcp as pc  # noqa: E402
import phone_mcp as ph  # noqa: E402


class MusicLibraryMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.music_dir = root / "Music"
        track = self.music_dir / "Daft Punk" / "Discovery" / "01 One More Time.flac"
        track.parent.mkdir(parents=True)
        track.write_bytes(b"fLaC")
        self.track_path = track

        self.db_path = root / "strawberry.db"
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE songs (title TEXT, artist TEXT, albumartist TEXT, album TEXT, track INT, disc INT, "
            "length INT, samplerate INT, bitdepth INT, bitrate INT, url TEXT, unavailable INT)"
        )
        conn.execute(
            "INSERT INTO songs VALUES (?, ?, ?, ?, 1, 1, 320, 44100, 16, 1000, ?, 0)",
            ("One More Time", "Daft Punk", "Daft Punk", "Discovery", f"file://{track}"),
        )
        conn.execute("CREATE TABLE playlists (name TEXT, ui_order INT, is_favorite INT)")
        conn.execute("INSERT INTO playlists VALUES ('Favorites', 0, 1)")
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_mcp_protocol_initialize_and_tools_list(self):
        init = ml.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init["result"]["serverInfo"]["name"], "ray-music-library-mcp")
        tl = ml.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in tl["result"]["tools"]}
        self.assertEqual(names, {"music_library_browse", "music_library_delete", "strawberry_status",
                                 "strawberry_search", "strawberry_play", "strawberry_control", "strawberry_playlist"})

    def test_no_tool_name_overlap_across_music_mcps(self):
        ml_names = {t["name"] for t in ml.TOOLS_DEFINITIONS}
        pc_names = {t["name"] for t in pc.TOOLS_DEFINITIONS}
        ph_names = {t["name"] for t in ph.TOOLS_DEFINITIONS}
        self.assertEqual(ml_names & pc_names, set())
        self.assertEqual(ml_names & ph_names, set())
        self.assertEqual(pc_names & ph_names, set())

    def test_strawberry_search_reads_db_and_signals_fallback(self):
        with mock.patch.object(ml, "STRAWBERRY_DB", self.db_path), \
             mock.patch.object(ml, "MUSIC_DIR", self.music_dir):
            out = ml.tool_strawberry_search({"query": "daft punk one more time"})
            self.assertIn("One More Time", out)
            self.assertIn("16b/44kHz", out)

            miss = ml.tool_strawberry_search({"query": "nonexistent track xyz"})
            self.assertIn("NOT_FOUND_LOCALLY", miss)

    def test_strawberry_play_not_found_guides_tier2_fallback(self):
        with mock.patch.object(ml, "STRAWBERRY_DB", self.db_path), \
             mock.patch.object(ml, "MUSIC_DIR", self.music_dir), \
             mock.patch("shutil.which", return_value="/usr/bin/strawberry"):
            out = ml.tool_strawberry_play({"query": "completely missing song"})
            self.assertIn("NOT_FOUND_LOCALLY", out)
            self.assertIn("pc_play_music", out)
            self.assertNotIn("deezer", out.lower())

    def test_strawberry_playlist_list(self):
        with mock.patch.object(ml, "STRAWBERRY_DB", self.db_path):
            out = ml.tool_strawberry_playlist({"action": "list"})
            self.assertIn("Favorites", out)

    def test_library_browse_and_delete_read_music_dir_here(self):
        (self.music_dir / ".trash").mkdir()
        (self.music_dir / "notes.txt").write_text("x")
        with mock.patch.object(ml, "MUSIC_DIR", self.music_dir.resolve()):
            top = ml.tool_music_library_browse({})
            self.assertIn("[DIR]  Daft Punk/ (1 audio files)", top)
            self.assertNotIn(".trash", top)
            self.assertNotIn("notes.txt", top)
            found = ml.tool_music_library_browse({"query": "one more"})
            self.assertIn("Daft Punk/Discovery/01 One More Time.flac", found)
            self.assertTrue(ml.tool_music_library_browse({"path": "../.."}).startswith("Error"))
            self.assertTrue(ml.tool_music_library_delete({"path": ".trash"}).startswith("Error"))
            out = ml.tool_music_library_delete({"path": "Daft Punk/Discovery/01 One More Time.flac"})
            self.assertIn("Music trash", out)
            self.assertFalse(self.track_path.exists())
            import dl_files
            self.assertEqual(len(dl_files.list_trash(self.music_dir.resolve())), 1)     # the file manager sees it


if __name__ == "__main__":
    unittest.main()
