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
    def test_sync_phone_is_two_way_by_default_and_asks_before_confirming(self):
        preview = {"message": "First two-way sync: check what it will do, then confirm.",
                   "needs_confirm": {"counts": {"push": 1, "pull": 2}, "pull": ["A/1.flac", "B/2.mp3"]}}
        with mock.patch.object(ml, "_server_req", return_value=preview) as req:
            out = ml.tool_music_sync_phone({})
        self.assertEqual(req.call_args[0][1], {"two_way": True, "dry_run": False, "confirm": False})
        self.assertIn("2 to PC", out)
        self.assertIn("A/1.flac", out)
        self.assertIn("confirm=true only after they agree", out)
        with mock.patch.object(ml, "_server_req", return_value={"message": "Synced 1"}) as req:
            ml.tool_music_sync_phone({"all_missing": True})
        self.assertNotIn("two_way", req.call_args[0][1])          # the one-way options still push from the PC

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
        self.assertIn("music_download_deezer", names)
        self.assertIn("strawberry_play", names)
        self.assertIn("pc_deezer_play", names)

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
            self.assertIn("pc_deezer_play", out)

    def test_strawberry_playlist_list(self):
        with mock.patch.object(ml, "STRAWBERRY_DB", self.db_path):
            out = ml.tool_strawberry_playlist({"action": "list"})
            self.assertIn("Favorites", out)

    def test_pc_deezer_play_launches_deezer_uri(self):
        with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/deezer-desktop" if x == "deezer-desktop" else None), \
             mock.patch.object(ml, "_server_req", return_value={"data": [{"id": 3135556, "title": "Harder Better Faster Stronger", "artist": {"name": "Daft Punk"}}]}), \
             mock.patch.object(ml, "_spawn_scoped") as spawn:
            out = ml.tool_pc_deezer_play({"query": "Harder Better Faster Stronger"})
            self.assertIn("Playing 'Harder Better Faster Stronger' by Daft Punk in Deezer", out)
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args[0][0], ["/usr/bin/deezer-desktop", "deezer://www.deezer.com/track/3135556"])


if __name__ == "__main__":
    unittest.main()
