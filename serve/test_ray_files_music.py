"""The file manager's Music root (root=music, ~/Music): list, download, zip, upload, manage and its guards.  Moved
from serve/test_ray_music.py when the music downloader and sync went (2026-12-27); the file manager keeps the root."""
from __future__ import annotations

import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import serve.server as srv


class FileManagerMusicRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.music_dir = (Path(self.tmp.name) / "Music").resolve()
        sample = self.music_dir / "Artist" / "Album" / "01 Song.flac"
        sample.parent.mkdir(parents=True)
        sample.write_bytes(b"0123456789ABCDEF" * 10)
        self.env = mock.patch.dict(os.environ, {"MUSIC_DIR": str(self.music_dir)})
        self.env.start()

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
        self.env.stop()
        self.tmp.cleanup()

    def _req(self, path: str, payload=None, headers=None):
        h = {"Authorization": "Bearer test-secret-key", **(headers or {})}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h)
        return urllib.request.urlopen(req, timeout=5.0)

    def test_file_manager_music_root_list_download_zip_manage_and_security(self):
        import io
        import zipfile

        # Hidden staging folder must not appear in listing and cannot be mutated
        staging = self.music_dir / ".staging"
        staging.mkdir(parents=True, exist_ok=True)
        (staging / "tmp.flac").write_bytes(b"tmp")

        # 1. List music root
        with self._req("/api/workspace/files?root=music") as r:
            body = json.loads(r.read().decode())
            self.assertEqual(body["root"], "music")
            self.assertEqual(Path(body["workspace"]).resolve(), self.music_dir.resolve())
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
        zips_dir = self.music_dir / ".ray-zips"
        # the server removes it just after the last byte, so the client may be a moment ahead
        import time
        for _ in range(50):
            if not (zips_dir.exists() and list(zips_dir.iterdir())):
                break
            time.sleep(0.05)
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
        self.assertEqual((self.music_dir / "Uploads" / "02 Track.flac").read_bytes(), b"fLaCNEW")

        # 5. Manage operations: mkdir, rename, trash, list trash, restore
        with self._req("/api/workspace/mkdir", {"path": "Playlists", "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.music_dir / "Playlists").is_dir())

        with self._req("/api/workspace/rename", {"path": "Uploads/02 Track.flac", "name": "02 Renamed.flac", "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.music_dir / "Uploads" / "02 Renamed.flac").is_file())

        with self._req("/api/workspace/trash", {"paths": ["Uploads/02 Renamed.flac"], "root": "music"}) as r:
            tr_res = json.loads(r.read().decode())
            tid = tr_res["done"][0]["id"]
        self.assertFalse((self.music_dir / "Uploads" / "02 Renamed.flac").exists())

        with self._req("/api/workspace/trash?root=music") as r:
            trash_items = json.loads(r.read().decode())["items"]
            self.assertEqual([x["id"] for x in trash_items], [tid])

        with self._req("/api/workspace/restore", {"ids": [tid], "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.music_dir / "Uploads" / "02 Renamed.flac").is_file())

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
