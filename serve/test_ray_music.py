"""Tests for serve/ray_music.py: ARL storage, path confinement, ~/Music browsing & trash,
auto-sync queue, HTTP routes, Range streaming, and auth/Origin guards."""
from __future__ import annotations

import json
import os
import stat
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import serve.ray_music as ray_music
import serve.server as srv


class MusicManagerUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.music_dir = root / "Music"
        self.config_dir = root / "config"
        self.state_dir = root / "state"
        self.mgr = ray_music.MusicManager(
            music_dir=self.music_dir,
            config_dir=self.config_dir,
            state_dir=self.state_dir,
        )
        # Create sample tracks
        alb = self.music_dir / "Daft Punk" / "Discovery"
        alb.mkdir(parents=True)
        (alb / "01 One More Time.flac").write_bytes(b"fLaC" + b"\x00" * 1024)
        (alb / "02 Aerodynamic.flac").write_bytes(b"fLaC" + b"\x00" * 2048)

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_blocks_traversal_and_hidden(self):
        self.assertIsNone(self.mgr.resolve_music_path("../etc/passwd"))
        self.assertIsNone(self.mgr.resolve_music_path(".staging/foo.flac"))
        self.assertIsNone(self.mgr.resolve_music_path(".trash/foo.flac"))
        self.assertIsNone(self.mgr.resolve_music_path("Daft Punk/.hidden.flac"))
        p = self.mgr.resolve_music_path("Daft Punk/Discovery/01 One More Time.flac")
        self.assertIsNotNone(p)
        self.assertTrue(p.is_file())

    def test_list_library_and_search(self):
        root_res = self.mgr.list_library()
        names = [x["name"] for x in root_res["items"]]
        self.assertEqual(names, ["Daft Punk"])
        self.assertEqual(root_res["items"][0]["tracks"], 2)

        q_res = self.mgr.list_library(query="aerodynamic")
        self.assertEqual(len(q_res["items"]), 1)
        self.assertTrue(q_res["items"][0]["path"].endswith("02 Aerodynamic.flac"))

    def test_trash_moves_safely_into_dot_trash(self):
        res = self.mgr.trash_library_item("Daft Punk/Discovery/02 Aerodynamic.flac")
        self.assertTrue(res["ok"])
        self.assertFalse((self.music_dir / "Daft Punk" / "Discovery" / "02 Aerodynamic.flac").exists())
        trashed = list((self.music_dir / ".trash").iterdir())
        self.assertEqual(len(trashed), 1)
        self.assertTrue(trashed[0].name.endswith("02 Aerodynamic.flac"))

    def test_write_rip_config_permissions_and_no_deezloader(self):
        default_cfg = Path(self.tmp.name) / "default.toml"
        default_cfg.write_text('[deezer]\narl = ""\nuse_deezloader = true\n', encoding="utf-8")
        with mock.patch.object(self.mgr, "tools", return_value={"ripDefaultConfig": str(default_cfg)}):
            arl = "a" * 96
            self.mgr.write_rip_config(arl)
        self.assertEqual(self.mgr.read_arl(), arl)
        mode = stat.S_IMODE(os.stat(self.mgr.rip_config).st_mode)
        self.assertEqual(mode, 0o600)
        text = self.mgr.rip_config.read_text(encoding="utf-8")
        self.assertIn("use_deezloader = false", text)

        # Public status never leaks the ARL string
        with mock.patch.object(self.mgr, "tools", return_value={"ffmpeg": "/bin/ffmpeg", "ffprobe": "/bin/ffprobe"}), \
             mock.patch.object(self.mgr, "check_account", return_value={"set": True, "checked": True, "valid": True, "lossless": True}):
            self.mgr._account = {"set": True, "checked": True, "valid": True, "lossless": True}
            pub = json.dumps(self.mgr.public_status())
        self.assertNotIn(arl, pub)

    def test_auto_sync_queue_and_delta_manifest(self):
        fake_bridge = mock.MagicMock()
        fake_bridge.get_status.return_value = {"connected": True}
        # Phone already has track 1 with exact same size, missing track 2
        t1_size = (self.music_dir / "Daft Punk" / "Discovery" / "01 One More Time.flac").stat().st_size
        manifest = json.dumps({"root": "/sdcard/Music", "files": {"Daft Punk/Discovery/01 One More Time.flac": t1_size}})
        calls = []

        def fake_enqueue(tool, args, timeout=25.0):
            calls.append((tool, args))
            if args.get("action") == "manifest":
                return manifest
            return "Synced 1 file(s) to /sdcard/Music."

        fake_bridge.enqueue_call.side_effect = fake_enqueue
        with mock.patch.object(srv, "PHONE_BRIDGE", fake_bridge):
            res = self.mgr.sync_to_phone(all_missing=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["synced"], 1)
        self.assertEqual(res["files"], ["Daft Punk/Discovery/02 Aerodynamic.flac"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1]["files"], ["Daft Punk/Discovery/02 Aerodynamic.flac"])


class MusicHttpRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.mgr = ray_music.MusicManager(
            music_dir=root / "Music",
            config_dir=root / "config",
            state_dir=root / "state",
        )
        sample = self.mgr.music_dir / "Artist" / "Album" / "01 Song.flac"
        sample.parent.mkdir(parents=True)
        sample.write_bytes(b"0123456789ABCDEF" * 10)

        self.orig_mgr = ray_music.MUSIC_MANAGER
        ray_music.MUSIC_MANAGER = self.mgr

        tok = srv.ByteTokenizer()
        engine = srv.MockEngine(tok, "ok", max_context=256)
        tpl = srv.ChatTemplate(Path(__file__).resolve().parent / "chat_template.jinja")
        self.svc = srv.Service(engine, tok, tpl)
        self.svc.api_key = "test-secret-key"
        self.httpd = srv.Server(("127.0.0.1", 0), srv.make_handler(self.svc))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        ray_music.MUSIC_MANAGER = self.orig_mgr
        self.tmp.cleanup()

    def _req(self, path: str, payload=None, headers=None):
        h = {"Authorization": "Bearer test-secret-key", **(headers or {})}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h)
        return urllib.request.urlopen(req, timeout=5.0)

    def test_status_and_library_and_settings(self):
        with mock.patch.object(self.mgr, "tools", return_value={"ffmpeg": "/bin/ffmpeg", "ffprobe": "/bin/ffprobe"}), \
             mock.patch.object(self.mgr, "check_account", return_value={"set": False, "checked": True}):
            with self._req("/api/music/status") as r:
                self.assertEqual(r.status, 200)
                body = json.loads(r.read().decode())
                self.assertTrue(body["helper"])
                self.assertTrue(body["settings"]["auto_sync_phone"])

            with self._req("/api/music/settings", {"auto_sync_phone": False}) as r:
                body = json.loads(r.read().decode())
                self.assertFalse(body["settings"]["auto_sync_phone"])

        with self._req("/api/music/library") as r:
            body = json.loads(r.read().decode())
            self.assertEqual([x["name"] for x in body["items"]], ["Artist"])

    def test_music_stream_supports_range_and_requires_auth(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/ray/music/stream?file=Artist/Album/01%20Song.flac")
        self.assertEqual(ctx.exception.code, 401)

        with self._req("/v1/ray/music/stream?file=Artist/Album/01%20Song.flac", headers={"Range": "bytes=0-15"}) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(r.read(), b"0123456789ABCDEF")

    def test_foreign_origin_blocked_on_music_post(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/music/settings", {"auto_sync_phone": True}, headers={"Origin": "https://evil.example"})
        self.assertEqual(ctx.exception.code, 403)

    def test_file_manager_music_root_list_download_zip_manage_and_security(self):
        import io
        import zipfile

        # Hidden staging folder must not appear in listing and cannot be mutated
        staging = self.mgr.music_dir / ".staging"
        staging.mkdir(parents=True, exist_ok=True)
        (staging / "tmp.flac").write_bytes(b"tmp")

        # 1. List music root
        with self._req("/api/workspace/files?root=music") as r:
            body = json.loads(r.read().decode())
            self.assertEqual(body["root"], "music")
            self.assertEqual(Path(body["workspace"]).resolve(), self.mgr.music_dir.resolve())
            paths = {f["path"]: f for f in body["files"]}
            self.assertIn("Artist/Album/01 Song.flac", paths)
            self.assertEqual(paths["Artist/Album/01 Song.flac"]["kind"], "audio")
            self.assertFalse(any(p.startswith(".") for p in paths))

        # 2. Single-file download via download-ticket
        with self._req("/api/workspace/download-ticket", {"file": "Artist/Album/01 Song.flac", "root": "music"}) as r:
            url = json.loads(r.read().decode())["url"]
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/{url}", timeout=5.0) as r:
            self.assertEqual(r.read(), b"0123456789ABCDEF" * 10)

        # 3. Folder zip download + automatic cleanup of music_dir/.ray-zips
        with self._req("/api/workspace/zip-ticket", {"paths": ["Artist"], "root": "music"}) as r:
            zres = json.loads(r.read().decode())
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/{zres['url']}", timeout=5.0) as r:
            zbytes = r.read()
        with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
            self.assertIn("Artist/Album/01 Song.flac", zf.namelist())
        zips_dir = self.mgr.music_dir / ".ray-zips"
        self.assertEqual(list(zips_dir.iterdir()) if zips_dir.exists() else [], [])

        # 4. Upload raw bytes into music root
        up_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/workspace/upload?file=Uploads/02%20Track.flac&root=music",
            data=b"fLaCNEW",
            headers={"Authorization": "Bearer test-secret-key", "Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(up_req, timeout=5.0) as r:
            up_body = json.loads(r.read().decode())
            self.assertEqual(up_body["root"], "music")
        self.assertEqual((self.mgr.music_dir / "Uploads" / "02 Track.flac").read_bytes(), b"fLaCNEW")

        # 5. Manage operations: mkdir, rename, trash, list trash, restore
        with self._req("/api/workspace/mkdir", {"path": "Playlists", "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.mgr.music_dir / "Playlists").is_dir())

        with self._req("/api/workspace/rename", {"path": "Uploads/02 Track.flac", "name": "02 Renamed.flac", "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.mgr.music_dir / "Uploads" / "02 Renamed.flac").is_file())

        with self._req("/api/workspace/trash", {"paths": ["Uploads/02 Renamed.flac"], "root": "music"}) as r:
            tr_res = json.loads(r.read().decode())
            tid = tr_res["done"][0]["id"]
        self.assertFalse((self.mgr.music_dir / "Uploads" / "02 Renamed.flac").exists())

        with self._req("/api/workspace/trash?root=music") as r:
            trash_items = json.loads(r.read().decode())["items"]
            self.assertEqual([x["id"] for x in trash_items], [tid])

        with self._req("/api/workspace/restore", {"ids": [tid], "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.mgr.music_dir / "Uploads" / "02 Renamed.flac").is_file())

        # 6. Security: reject unknown roots and internal .staging mutations
        for bad_root in ("etc", "../Music", "home"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(f"/api/workspace/files?root={urllib.request.quote(bad_root)}")
            self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/workspace/trash", {"paths": [".staging/tmp.flac"], "root": "music"})
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
